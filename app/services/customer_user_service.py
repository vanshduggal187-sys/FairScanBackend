from typing import Any
from uuid import UUID

from app.database import CustomerUserRepository
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.customer_users import CustomerUserItem, CustomerUserListResponse, CustomerUserQuery
from app.services.errors import BrandNotFoundError, RoleNotAllowedError
from app.services.page_cursor import PageCursor
from app.services.search_pattern import SearchPattern


class CustomerUserService:
    """The people of a customer brand who use the customer portal. One database round trip per page.

    Their names, emails and phones are personal data: only the roles that support customers may read them,
    and the database checks the admin's role and status again, so a demoted or disabled admin is refused at
    once, not when their access token expires. A refusal comes before "no such company", so an admin who may
    not read users cannot learn which companies exist either.
    """

    def __init__(self, users: CustomerUserRepository, cursor: PageCursor) -> None:
        self._users = users
        self._cursor = cursor
        self._search = SearchPattern()
        self._reader_roles = ("SUPER_ADMIN", "OPERATIONS", "SUPPORT")  # VIEWER may not see contact details

    def list_users(self, brand_id: UUID, query: CustomerUserQuery, admin: AdminPrincipal) -> CustomerUserListResponse:
        self._expect_allowed(admin.role in self._reader_roles)  # fast answer from the token; the database checks again
        before_created_at, before_user_id = (
            self._cursor.decode(query.cursor, self._cursor.moment, UUID) if query.cursor else (None, None)
        )
        rows = self._users.list_users(
            admin_id=admin.platform_admin_id,
            allowed_roles=self._reader_roles,
            brand_id=brand_id,
            status=query.status,
            role=query.role,
            pattern=self._search.contains(query.q),
            before_created_at=before_created_at,
            before_user_id=before_user_id,
            row_limit=query.limit + 1,  # one extra row says whether there is a next page
        )
        if not rows:  # the statement always returns at least one row
            raise RuntimeError("customer_users.list_users returned no row")
        self._expect_allowed(rows[0]["allowed"])
        if rows[0]["found_brand_id"] is None:
            raise BrandNotFoundError("This company does not exist or was removed.")
        users = [row for row in rows if row["customer_user_id"] is not None]  # a brand with none: one empty row
        page = users[: query.limit]
        return CustomerUserListResponse(
            items=[self._item(row) for row in page],
            next_cursor=self._cursor.encode(page[-1]["created_at"].isoformat(), str(page[-1]["customer_user_id"]))
            if len(users) > query.limit
            else None,
        )

    def _expect_allowed(self, allowed: bool) -> None:
        if not allowed:
            raise RoleNotAllowedError(
                "Your account may not see a company's users (names, emails, phones). Ask a super admin."
            )

    def _item(self, row: dict[str, Any]) -> CustomerUserItem:
        return CustomerUserItem(
            customer_user_id=row["customer_user_id"],
            brand_id=row["brand_id"],
            full_name=row["full_name"],
            email=row["email"],
            phone=row["phone"],
            designation=row["designation"],
            role=row["role"],
            status=row["status"],
            last_login_at=row["last_login_at"],
            created_at=row["created_at"],
            locked_until=row["locked_until"],
        )
