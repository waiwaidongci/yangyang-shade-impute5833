"""生成逐单元交班项、回测统计与冻结证据表，附实测编号和累计权重。"""

from .neighbors import plan_cell
from .settings import FIELDS, SIGNED_ACTIVE, SIGNED_STOPPED


def make_table(key, title, columns, rows):
    data = [{name: round(value, 6) if isinstance(value, float) else value
             for name, value in row.items()} for row in rows]
    return {'key': key, 'title': title, 'columns': columns, 'rows': data}


def build_donor_rows(rows):
    """供体来自同档的训练、留出与待补读数；目标字段为实测或活动已签补记时可用。"""
    grouped = {}
    for row in rows:
        grouped.setdefault(row['shade_class'], []).append(row)
    return grouped


def _lineage_columns(plan):
    return {
        'source_reading_ids': ';'.join(reading_id for reading_id, _, _ in plan.roots),
        'source_fields': ';'.join(field for _, field, _ in plan.roots),
        'cumulative_weights': ';'.join(f'{share:.6f}' for _, _, share in plan.roots),
        'max_cumulative_weight': max((share for _, _, share in plan.roots), default=None),
    }


def handover(pending_rows, references, options, signed, corrections, donor_rows):
    cells = []
    for row in pending_rows:
        for field in FIELDS:
            if row[field] is not None:
                continue
            key = (row['reading_id'], field)
            correction = corrections.get(key)
            if correction is not None:
                # 签核前入账的人工更正，按实测口径参与下游借用。
                cells.append({'reading_id': row['reading_id'], 'batch_id': row['batch_id'], 'field': field,
                              'shade_class': row['shade_class'], 'proposed_value': correction['value'],
                              'donors': 0, 'nearest_distance': None, 'reason': '人工更正入账',
                              'source_reading_ids': row['reading_id'], 'source_fields': field,
                              'cumulative_weights': '1.000000', 'max_cumulative_weight': 1.0,
                              'correction_note': correction['note'], 'signed_status': '',
                              'lineage': [[row['reading_id'], field, 1.0]]})
                continue
            existing = signed.get(key)
            if existing is not None and existing['status'] == SIGNED_ACTIVE:
                roots = [tuple(item) for item in existing['lineage']]
                cells.append({'reading_id': row['reading_id'], 'batch_id': row['batch_id'], 'field': field,
                              'shade_class': row['shade_class'], 'proposed_value': existing['value'],
                              'donors': existing['donors'], 'nearest_distance': existing['nearest_distance'],
                              'reason': '沿用已签补记',
                              'source_reading_ids': ';'.join(reading_id for reading_id, _, _ in roots),
                              'source_fields': ';'.join(f for _, f, _ in roots),
                              'cumulative_weights': ';'.join(f'{share:.6f}' for _, _, share in roots),
                              'max_cumulative_weight': max((share for _, _, share in roots), default=None),
                              'correction_note': '', 'signed_status': SIGNED_ACTIVE,
                              'lineage': [list(item) for item in roots]})
                continue
            plan = plan_cell(row, field, references, options['neighbors'], options['min_anchors'],
                             donor_rows, signed)
            cells.append({'reading_id': row['reading_id'], 'batch_id': row['batch_id'], 'field': field,
                          'shade_class': row['shade_class'], 'proposed_value': plan.value,
                          'donors': plan.donors, 'nearest_distance': plan.nearest, 'reason': plan.reason,
                          **_lineage_columns(plan), 'correction_note': '',
                          'signed_status': SIGNED_STOPPED if existing else '',
                          'lineage': [list(item) for item in plan.roots]})
    return cells


MISSING_COLUMNS = ['reading_id', 'batch_id', 'field', 'shade_class', 'proposed_value', 'donors',
                   'nearest_distance', 'reason', 'source_reading_ids', 'source_fields',
                   'cumulative_weights', 'max_cumulative_weight', 'correction_note', 'signed_status']


def assemble(cells, details, scores, references):
    ready = sum(row['proposed_value'] is not None for row in cells)
    compared = sum(row['compared'] for row in scores)
    stopped = sum(1 for row in cells if row['signed_status'] == 'stopped')
    frozen = [{'shade_class': shade, 'field': field, 'training_rows': len(ref.rows),
               'training_scale': ref.scales[field], 'training_median': ref.medians[field]}
              for shade, ref in sorted(references.items()) for field in FIELDS]
    warnings = ['遮挡回测评估单字段随机缺测，设备断连造成的多列缺测可能没有足够近邻。']
    if stopped:
        warnings.append(f'{stopped} 个已签补记受上游实测更新影响已停借，重算签核合格前不得继续借用。')
    export_cells = [{key: row[key] for key in MISSING_COLUMNS} for row in cells]
    return {
        'summary': f'{len(details)} 个留出读数单元完成遮挡，其中 {compared} 个可进行同口径对比。'
                   f'{len(cells)} 个待补单元中，{ready} 个有建议值，{len(cells)-ready} 个需人工补测。',
        'metrics': {'留出遮挡单元': len(details), '有效配对覆盖率': round(compared / len(details), 6),
                    '可建议单元': ready, '待人工补测单元': len(cells) - ready,
                    '停借待重算单元': stopped},
        'warnings': warnings,
        'cells': cells,
        'tables': [
            make_table('missing_cells', '缺测建议交班', MISSING_COLUMNS, export_cells),
            make_table('holdout_mae', '分字段遮挡误差',
                       ['field', 'attempted', 'compared', 'knn_mae', 'median_mae'], scores),
            make_table('masked_holdout', '留出遮挡明细',
                       ['reading_id', 'batch_id', 'field', 'actual', 'predicted', 'baseline', 'reason'], details),
            make_table('frozen_reference', '训练尺度与基准',
                       ['shade_class', 'field', 'training_rows', 'training_scale', 'training_median'], frozen),
        ],
    }
