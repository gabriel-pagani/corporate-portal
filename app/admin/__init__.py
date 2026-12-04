"""O admin do portal, um módulo por serviço. O autodiscover do Django só importa app.admin, então os módulos entram aqui."""
from . import users, dashboards, customers_vendors, toners, notifications  # noqa: F401
