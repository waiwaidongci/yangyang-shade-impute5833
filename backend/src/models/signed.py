from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class SignedCell(Base):
    """已签核补记：携带实测根谱系与累计权重，受上游更新牵连时停借。"""

    __tablename__ = 'signed_cells'
    __table_args__ = (UniqueConstraint('dataset_id', 'reading_id', 'field', name='uq_signed_cell'),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey('datasets.id'), index=True)
    reading_id: Mapped[str] = mapped_column(String(40), index=True)
    field: Mapped[str] = mapped_column(String(16))
    value: Mapped[float]
    donors: Mapped[int]
    nearest_distance: Mapped[float | None]
    # [[reading_id, field, weight], ...] 展开到实测根的借用谱系
    lineage: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), index=True)
    source_run_id: Mapped[int] = mapped_column(ForeignKey('analysis_runs.id'))
    signed_run_id: Mapped[int] = mapped_column(ForeignKey('analysis_runs.id'))
    signed_at: Mapped[str] = mapped_column(String(32))
