from sqlalchemy import inspect, text

from src.config.database import Base, engine
from src.models import account, audit, dataset, review, run, signed  # noqa: F401

# create_all 只建新表；已存在的 analysis_runs 需要补齐后续版本新增列。
_RUN_COLUMNS = ('corrections', 'frozen_export', 'recompute_of')


def bootstrap():
    Base.metadata.create_all(engine)
    inspector = inspect(engine)
    if 'analysis_runs' not in inspector.get_table_names():
        return
    existing = {column['name'] for column in inspector.get_columns('analysis_runs')}
    with engine.begin() as connection:
        for name in _RUN_COLUMNS:
            if name not in existing:
                connection.execute(text(f'ALTER TABLE analysis_runs ADD COLUMN {name} JSON'))
