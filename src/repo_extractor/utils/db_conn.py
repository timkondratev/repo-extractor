# v0.4
from neo4j import GraphDatabase


class Neo4jConnection:

    def __init__(self, uri="bolt://localhost:7687", user="neo4j", password="password"):
        self.driver = GraphDatabase.driver(uri, auth=(user, password))

    def close(self):
        self.driver.close()


    def query(self, query, db='neo4j', **params):
        with self.driver.session(database=db) as session:
            response = list(session.run(query, **params))
        return response
    
    def get_session(self, db='neo4j'):
        return self.driver.session(database=db)

    #define __enter__ and __exid__ to use 'with'
    def __enter__(self):
        return self
    
    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

if __name__ == "__main__":

    conn = Neo4jConnection()
    print(conn.query('MATCH (n:Package) RETURN n LIMIT 25', nnn=0)[0])

    conn.close()
