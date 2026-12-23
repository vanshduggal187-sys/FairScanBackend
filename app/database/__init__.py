"""Database layer: connection pool and repositories.

No SQL text lives here. Repositories extend BaseRepository and call
Database.fetch_one / fetch_all / fetch_value / execute with a query name; the
SQL comes from the YAML files in app/queries (loaded by QueryLoader).
"""

from app.database.admin_auth_repository import AdminAuthRepository
from app.database.alert_repository import AlertRepository
from app.database.base_repository import BaseRepository
from app.database.batch_repository import BatchRepository
from app.database.code_job_repository import CodeJobRepository
from app.database.company_repository import CompanyRepository
from app.database.connection import Database
from app.database.audit_log_repository import AuditLogRepository
from app.database.customer_user_repository import CustomerUserRepository
from app.database.device_repository import DeviceRepository
from app.database.errors import DatabaseBusyError, DatabaseUnavailableError
from app.database.health_repository import HealthRepository
from app.database.query_store import Query, QueryError, QueryLoader, QueryStore
from app.database.scan_activity_repository import ScanActivityRepository
from app.database.scan_repository import ScanRepository

__all__ = [
    "AdminAuthRepository",
    "AlertRepository",
    "BaseRepository",
    "BatchRepository",
    "CodeJobRepository",
    "CompanyRepository",
    "AuditLogRepository",
    "CustomerUserRepository",
    "Database",
    "DatabaseBusyError",
    "DatabaseUnavailableError",
    "DeviceRepository",
    "HealthRepository",
    "Query",
    "QueryError",
    "QueryLoader",
    "QueryStore",
    "ScanActivityRepository",
    "ScanRepository",
]
