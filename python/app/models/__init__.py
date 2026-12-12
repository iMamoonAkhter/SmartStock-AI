"""Authoritative SQLAlchemy business metadata, owned by the FastAPI service."""

from app.core.database import Base
from app.models.data_quality import (
    SalesDayCoverage,
    SalesDayCoverageEvent,
    SalesOverlapCase,
    SalesOverlapResolution,
    SalesQualityIntent,
    SalesSource,
    SalesSourceEvent,
    SalesTrainingPreview,
)
from app.models.identity import Role, Store, StoreMembership, User
from app.models.imports import (
    DatasetImport,
    DatasetImportError,
    DatasetImportRow,
    HistoricalSale,
    ImportColumnMapping,
)
from app.models.inventory import (
    Category,
    InventoryBatch,
    Product,
    StockMovement,
    Supplier,
)
from app.models.ml import MLEvaluationResult, MLModelVersion, MLTrainingRun
from app.models.pos import (
    PosReturn,
    PosReturnAllocation,
    PosReturnItem,
    PosSale,
    PosSaleBatchAllocation,
    PosSaleItem,
)
from app.models.receiving import StockAdjustment, StockReceipt, StockReceiptItem
from app.models.reviewed_datasets import (
    ReviewedDataset,
    ReviewedDatasetBlock,
    ReviewedDatasetEvent,
    ReviewedDatasetProduct,
    ReviewedDatasetSource,
    ReviewedDatasetTrainingLink,
    ReviewedDatasetWriteIntent,
)
from app.models.serving import (
    MLForecastPoint,
    MLForecastRun,
    MLModelActivationEvent,
    MLModelRelease,
    MLReorderAssessment,
)

__all__ = [
    "Base",
    "Category",
    "DatasetImport",
    "DatasetImportError",
    "DatasetImportRow",
    "HistoricalSale",
    "ImportColumnMapping",
    "InventoryBatch",
    "MLEvaluationResult",
    "MLForecastPoint",
    "MLForecastRun",
    "MLModelActivationEvent",
    "MLModelRelease",
    "MLModelVersion",
    "MLReorderAssessment",
    "MLTrainingRun",
    "PosReturn",
    "PosReturnAllocation",
    "PosReturnItem",
    "PosSale",
    "PosSaleBatchAllocation",
    "PosSaleItem",
    "Product",
    "ReviewedDataset",
    "ReviewedDatasetBlock",
    "ReviewedDatasetEvent",
    "ReviewedDatasetProduct",
    "ReviewedDatasetSource",
    "ReviewedDatasetTrainingLink",
    "ReviewedDatasetWriteIntent",
    "Role",
    "SalesDayCoverage",
    "SalesDayCoverageEvent",
    "SalesOverlapCase",
    "SalesOverlapResolution",
    "SalesQualityIntent",
    "SalesSource",
    "SalesSourceEvent",
    "SalesTrainingPreview",
    "StockAdjustment",
    "StockMovement",
    "StockReceipt",
    "StockReceiptItem",
    "Store",
    "StoreMembership",
    "Supplier",
    "User",
]
