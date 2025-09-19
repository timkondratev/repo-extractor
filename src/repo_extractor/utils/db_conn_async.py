# v0.4
from neo4j import AsyncGraphDatabase


class AsyncNeo4jConnection:

    def __init__(self, uri="bolt://localhost:7687", user="neo4j", password="password"):
        self.driver = AsyncGraphDatabase.driver(uri, auth=(user, password))
        self.count = 0

    async def close(self):
        await self.driver.close()


    async def query(self, query, db='neo4j', **params):
        self.count += 1
        res = []
        async with self.driver.session(database=db) as session:
            response = await session.run(query, **params)
            async for record in response:
                res.append(record)
        return res
    
    async def get_session(self, db='neo4j'):
        return self.driver.session(database=db)

    #define __enter__ and __exid__ to use 'with'
    async def __aenter__(self):
        return self
    
    async def __aexit__(self, exc_type, exc, tb):
        await self.close()
        return False

    

if __name__ == "__main__":
    pass
