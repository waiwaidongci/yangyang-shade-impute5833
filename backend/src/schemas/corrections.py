from pydantic import BaseModel, ConfigDict, Field

from src.domain.settings import FIELDS


class CorrectionCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    reading_id: str = Field(min_length=1, max_length=40)
    field: str
    value: float
    note: str = Field(min_length=4, max_length=1000)


class CorrectionInfo(BaseModel):
    run_id: int
    reading_id: str
    field: str
    value: float
    note: str
    created_at: str


class MeasurementUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    reading_id: str = Field(min_length=1, max_length=40)
    field: str
    value: float


class MeasurementUpdateInfo(BaseModel):
    dataset_id: int
    reading_id: str
    field: str
    previous_value: float
    new_value: float
    stopped_cells: list[str]
    recompute_run_id: int
