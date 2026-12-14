"""FairScan backend (FastAPI).

Request flow is always  api  ->  services  ->  database  ->  queries (YAML).

- app/api        HTTP routes only: validate input, call a service, return its result.
- app/services   Business rules. Never builds SQL; talks to repositories.
- app/database   Connection pool and repositories. Holds no SQL text: every
                 statement is fetched by name from the YAML files in app/queries.
- app/queries    One YAML file per area with all SQL statements.
"""
