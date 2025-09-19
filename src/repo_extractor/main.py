from dataclasses import dataclass, field
from datetime import datetime
from typing import Set, TypedDict, List, Tuple, Dict

import pygit2
from pathlib import Path

from repo_extractor.utils.db_conn import Neo4jConnection
from repo_extractor.env import git_repo, neo4j_password, neo4j_uri


class TreeObject(TypedDict):
    name: str
    filemode: str
    oid: str


class CommitObject(TypedDict):
    """
    tree: str #oid
    parent: str[] #oid
    author: {name:str, email:str, timestamp:str}
    committer: {name:str, email:str, timestamp:str}
    message: str
    """

    tree: str
    parents: List[str]
    author: Tuple[str, str, int]
    committer: Tuple[str, str, int]
    message: str


# TODO Simple tags are not fetched?
class TagObject(TypedDict):
    """
    object: str #oid
    tag: str
    tagger: {name:str, email:str, timestamp:str}
    message: str
    """

    object: str
    tag: str
    tagger: Tuple[str, str, int]
    message: str


@dataclass(slots=True)
class ObjectCache:
    blobs: Set[str] = field(default_factory=set)
    trees: Dict[str, List[TreeObject]] = field(default_factory=dict)
    commits: Dict[str, CommitObject] = field(default_factory=dict)
    tags: Dict[str, TagObject] = field(default_factory=dict)
    authors: Set[str] = field(default_factory=set)

    def to_dict_with_keys(self) -> dict:
        # Convert Oids to strings (Neo4j won’t understand Oid objects)
        return {
            "blobs": list(self.blobs),
            "trees": list(self.trees.keys()),
            "commits": list(self.commits.keys()),
            "tags": list(self.tags.keys()),
            "authors": list(self.authors),
        }


def signature_to_tuple(sig: pygit2.Signature) -> Dict:
    timestamp = datetime.fromtimestamp(sig.time)
    timestamp_str = timestamp.isoformat() + "Z"
    return {"name": sig.name, "email": sig.email, "timestamp": timestamp_str}


def load_indexes(nc: Neo4jConnection):
    QRYS = [
        "CREATE CONSTRAINT git_oid FOR (n:GitObject) REQUIRE n.oid IS UNIQUE",
        "CREATE CONSTRAINT git_authors FOR (n:GitAuthor) REQUIRE n.email IS UNIQUE",
    ]
    results = []
    for QRY in QRYS:
        results.append(nc.query(QRY))
    return results


def clear_database(nc: Neo4jConnection):
    QRY = """
CALL
{
    MATCH (a)
    DETACH DELETE a
}
IN TRANSACTIONS
"""
    return nc.query(QRY)


def load_oids(nc: Neo4jConnection, object_cache: ObjectCache):
    QRY = """
CALL
{
    WITH $object_cache.blobs AS blobs, 
        $object_cache.trees AS trees, 
        $object_cache.commits AS commits, 
        $object_cache.tags AS tags,
        $object_cache.authors AS authors
    FOREACH (oid IN blobs |
        CREATE (b:Blob :GitObject {oid:oid})
    )
    FOREACH (oid IN trees |
        CREATE (b:Tree :GitObject {oid:oid})
    )
    FOREACH (oid IN commits |
        CREATE (b:Commit :GitObject {oid:oid})
    )
    FOREACH (oid IN tags |
        CREATE (b:Tag :GitObject {oid:oid})
    )
    FOREACH (email IN authors |
        CREATE (b:GitAuthor {email:email})
    )
}
IN TRANSACTIONS
"""
    return nc.query(QRY, object_cache=object_cache.to_dict_with_keys())


def load_properties_and_edges(nc: Neo4jConnection, object_cache: ObjectCache):
    """
    trees
    commits
    tags
    """

    QRY_TREES = """
CALL
{
    UNWIND $trees AS tree
    MATCH (t:GitObject {oid:tree[0]})
    UNWIND tree[1] AS child
    MATCH (c:GitObject  {oid:child.oid})
    CREATE (t)-[:CONTAINS {name:child.name, filemode:child.filemode}]->(c)
}
IN TRANSACTIONS
"""

    QRY_COMMITS = """
CALL
{
    UNWIND $commits AS commit_
    MATCH (c:GitObject {oid:commit_[0]})
    
    WITH c, commit_[1] AS commit
    MATCH (a:GitAuthor {email:commit.author.email})
    MATCH (b:GitAuthor {email:commit.committer.email})
    MATCH (t:GitObject {oid:commit.tree})
    
    SET c.authored_at = datetime(commit.author.timestamp)
    SET c.committed_at = datetime(commit.committer.timestamp)
    SET c.message = commit.message
    CREATE (a)-[:AUTHORED]->(c)
    CREATE (b)-[:COMMITTED]->(c)
    CREATE (c)-[:POINTS_TO]->(t)

    WITH commit, c
    UNWIND commit.parents AS parent
    MATCH (p:GitObject {oid:parent})
    CREATE (c)-[:HEADS]->(p)
}
IN TRANSACTIONS
"""

    trees = [(i, j) for i, j in object_cache.trees.items()]
    commits = [(i, j) for i, j in object_cache.commits.items()]
    # tags = [ (i, j) for i, j in  object_cache.tags.items()]

    return nc.query(QRY_TREES, trees=trees), nc.query(QRY_COMMITS, commits=commits)


def prepare_oids() -> ObjectCache:
    repo_path = Path(git_repo).resolve()
    # Open the repo
    repo = pygit2.Repository(str(repo_path))
    odb = repo.odb  # Object database
    object_cache: ObjectCache = ObjectCache()

    for _oid in odb:
        oid = str(_oid)
        obj = repo[oid]
        match obj.type:
            case pygit2.GIT_OBJECT_BLOB:
                object_cache.blobs.add(oid)

            case pygit2.GIT_OBJECT_TREE:
                # assert obj is pygit2.Tree
                object_cache.trees[oid] = [
                    TreeObject(name=i.name, filemode=i.filemode.name, oid=str(i.id))
                    for i in obj  # type: ignore
                ]
                # print(object_cache.trees[oid])

            case pygit2.GIT_OBJECT_COMMIT:
                # assert obj is pygit2.Commit
                object_cache.commits[oid] = CommitObject(
                    tree=str(obj.tree_id),
                    parents=[str(i) for i in obj.parent_ids],
                    author=signature_to_tuple(obj.author),
                    committer=signature_to_tuple(obj.committer),
                    message=obj.message,
                )
                object_cache.authors.add(obj.author.email)
                object_cache.authors.add(obj.committer.email)

            case pygit2.GIT_OBJECT_TAG:
                # assert obj is pygit2.Tag
                object_cache.tags[oid] = TagObject(
                    object=str(obj.target),
                    tag=obj.name,
                    tagger=signature_to_tuple(obj.tagger),
                    message=obj.message,
                )
                object_cache.authors.add(obj.tagger.email)

    return object_cache


def main():
    object_cache = prepare_oids()

    with Neo4jConnection(uri=neo4j_uri, password=neo4j_password) as nc:
        # print(load_indexes(nc))
        print(clear_database(nc))
        print(load_oids(nc, object_cache))
        print(load_properties_and_edges(nc, object_cache))

        # TODO add:
        # branches
        # releases
        # indexes for time
        # mail mapping


if __name__ == "__main__":
    main()
