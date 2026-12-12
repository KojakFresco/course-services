from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class MaterialsImportReceipt:
    id: str
    status: Literal["processing"]
