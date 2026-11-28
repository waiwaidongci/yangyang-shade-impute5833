from fastapi import APIRouter, Query

from src.controllers.dependencies import Actor, Db, Writer
from src.schemas.corrections import MeasurementUpdate, MeasurementUpdateInfo
from src.schemas.datasets import DatasetImport, DatasetInfo
from src.services import measurements
from src.services.catalog import get_dataset, import_dataset, list_datasets, overview

router = APIRouter(prefix='/datasets')


@router.get('', response_model=list[DatasetInfo])
def datasets(session: Db, actor: Actor):
    return list_datasets(session)


@router.get('/{dataset_id}')
def detail(dataset_id: int, session: Db, actor: Actor, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
    dataset = get_dataset(session, dataset_id)
    return {**overview(dataset), 'rows': dataset.rows[offset:offset + limit]}


@router.post('', response_model=DatasetInfo, status_code=201)
def insert(payload: DatasetImport, session: Db, actor: Writer):
    return import_dataset(session, payload, actor.id)


@router.patch('/{dataset_id}/measurements', response_model=MeasurementUpdateInfo)
def update_measurement(dataset_id: int, payload: MeasurementUpdate, session: Db, actor: Writer):
    return measurements.update_measurement(session, dataset_id, payload, actor)
