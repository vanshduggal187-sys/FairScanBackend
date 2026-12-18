"""All SQL used by FairScan, kept in YAML files (one file per area).

Each file maps a query key to its SQL. The query's full name is
"<file name>.<key>", for example "scans.verify_scan" in scans.yaml:

    verify_scan:
      description: One line on what the query does.
      sql: |
        SELECT ...
        FROM public.fn_verify_scan(p_token_hash => :token_hash, ...)

Rules:
- Parameters are written as :name (letters, digits, underscore). The same name
  may appear more than once. '::type' casts are fine.
- Do not put ':' directly before a letter inside a string literal, or it will be
  read as a parameter.
- Write '%' normally (e.g. LIKE 'a%'); the loader escapes it for psycopg.
- One statement per query. Keys are lowercase snake_case and unique in the file.

app/database/query_store.py loads and checks every file at startup.
"""
