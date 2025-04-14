from __future__ import annotations

from pydantic import BaseModel, Field

from decisionops.schemas.common import PrincipalRole


class PrincipalContext(BaseModel):
    principal_id: str
    tenant_id: str
    roles: list[PrincipalRole] = Field(default_factory=list)
    allowed_model_keys: list[str] = Field(default_factory=list)

    def has_role(self, role: PrincipalRole) -> bool:
        return role in self.roles

    def can_access_model(self, model_key: str) -> bool:
        return not self.allowed_model_keys or model_key in self.allowed_model_keys
