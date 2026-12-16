"""SQL used by the application. Kept in one place so every query is easy to review
for company scoping: any query touching business data must filter on company_id."""

FIND_CREDENTIAL = """
    SELECT identity, company_id, role
    FROM credentials
    WHERE token_hash = %s
"""
