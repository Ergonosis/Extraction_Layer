"""CRM blueprint package."""

from flask import Blueprint

bp = Blueprint('crm', __name__)

from src.api.crm_bp import routes  # noqa: F401
