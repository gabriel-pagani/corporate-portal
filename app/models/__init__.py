"""Os models do portal, um módulo por serviço. Todos são importados aqui para o Django achá-los."""
from .users import Sector, CostCenter, User, Group, ServiceAccess, HomeLayout, LoginAttempt, LoginFailure, LoginLog, TwoFactorDevice
from .dashboards import Dashboard, GroupDashboards
from .customers_vendors import (
    ContributorCnae, ContributorLegalNature, ContributorState,
    CustomerVendorLink, CustomerVendorRegistration, CustomerVendorDocument,
)
from .contacts import Contact
from .toners import TonerLocation, Toner, TonerMovement, TonerRequest, TonerRequestItem
from .notifications import Notification
# library_upload_to fica aqui porque a migration 0017 o importa de app.models
from .library import LibraryFolder, LibraryDocument, library_upload_to
