"""领域层：累计权重过半拦截、扩组稀释、零距离与借用谱系重算。"""

from src.domain.neighbors import fit_reference, plan_cell, select_donors, Donor, expand_roots
from src.domain.reports import handover

K = 5
MIN_ANCHORS = 2


def _row(reading_id, mesh, temp, rh, par):
    return {'reading_id': reading_id, 'batch_id': 'TR-01', 'partition': 'train',
            'shade_class': mesh, 'temp_c': temp, 'rh_pct': rh, 'par': par}


def _reference(rows):
    return fit_reference(rows, K)


def test_weight_cap_blocks_single_dominant_observed():
    # 最近供体在原 k 近邻里权重过半；由近及远扩组后可稀释到合规，取首个合规的最短总距离组。
    distances = [0.08, 0.20, 0.34, 0.50, 0.68, 0.88, 1.10, 1.34, 1.60, 1.88, 2.18, 2.50]
    candidates = [Donor(f'D{i:02d}', 'par', distance, 100.0 + i) for i, distance in enumerate(distances)]
    group, weights, roots, reason = select_donors(candidates, K)
    assert reason == ''
    assert max(roots.values()) <= 0.5 + 1e-9
    # 前 5 个近邻里 D00 权重约 0.523 已过半，因此合规组必须扩到 6 个
    assert len(group) == 6
    # 选中的是距离最短的前 N 个（总距离最短）
    assert [d.reading_id for d in group] == [f'D{i:02d}' for i in range(len(group))]


def test_undilutable_dominance_escalates_to_manual_rerun():
    # 最近供体近到任何倒数加权组合都无法把它压到一半以内：全池用尽仍不合规则转补测。
    distances = [0.01] + [0.5 + i * 0.4 for i in range(11)]
    candidates = [Donor(f'D{i:02d}', 'par', distance, 100.0 + i) for i, distance in enumerate(distances)]
    group, weights, roots, reason = select_donors(candidates, K)
    assert group is None
    assert '人工补测' in reason


def test_zero_distance_single_donor_falls_back_to_positive_pool():
    rows = [_row('TR-01-01', 'mesh30', 20.0, 60.0, 100.0)]
    rows += [_row(f'TR-01-{i:02d}', 'mesh30', 20.0 + i, 60.0 + i, 100.0 + i * 10) for i in range(1, 8)]
    refs = _reference(rows)
    target = _row('PE-01-02', 'mesh30', 20.0, 60.0, None)
    plan = plan_cell(target, 'par', refs, K, MIN_ANCHORS,
                     {m: ref.rows for m, ref in refs.items()}, {})
    # 单个零距离供体权重恒为 1，必须回退到正距离供体组合
    assert plan.value is not None
    assert 'TR-01-01' not in plan.donor_ids or max(s for _, _, s in plan.roots) <= 0.5 + 1e-9
    assert max(s for _, _, s in plan.roots) <= 0.5 + 1e-9


def test_zero_distance_pair_is_compliant():
    rows = [_row('TR-01-01', 'mesh30', 20.0, 60.0, 100.0),
            _row('TR-01-02', 'mesh30', 20.0, 60.0, 110.0)]
    rows += [_row(f'TR-01-{i:02d}', 'mesh30', 25.0 + i, 70.0, 300.0 + i) for i in range(3, 9)]
    refs = _reference(rows)
    target = _row('PE-01-03', 'mesh30', 20.0, 60.0, None)
    plan = plan_cell(target, 'par', refs, K, MIN_ANCHORS,
                     {m: ref.rows for m, ref in refs.items()}, {})
    assert plan.donors == 2
    assert set(plan.donor_ids) == {'TR-01-01', 'TR-01-02'}


def test_manual_when_pool_too_small():
    candidates = [Donor('A', 'par', 0.1, 1.0), Donor('B', 'par', 9.0, 2.0)]
    group, weights, roots, reason = select_donors(candidates, K)
    # 极端距离下即便两个供体，近供体仍过半，且没有更多供体可稀释
    if group is not None:
        assert max(roots.values()) <= 0.5 + 1e-9
    else:
        assert reason


def test_signed_donor_lineage_expands_to_observed_roots():
    # 已签补记本身借自两个实测根（各 0.5）
    signed = {('PE-02-01', 'par'): {
        'value': 200.0, 'donors': 2, 'nearest_distance': 0.2, 'status': 'active',
        'lineage': [['TR-01-01', 'par', 0.5], ['TR-01-02', 'par', 0.5]]}}
    donor_row = _row('PE-02-01', 'mesh30', 20.5, 60.5, None)
    rows = [_row(f'TR-01-{i:02d}', 'mesh30', 22.0 + i * 0.4, 62.0 + i * 0.4, 150.0 + i) for i in range(1, 10)]
    refs = _reference(rows)
    target = _row('PE-03-01', 'mesh30', 20.6, 60.6, None)
    plan = plan_cell(target, 'par', refs, K, MIN_ANCHORS,
                     {'mesh30': refs['mesh30'].rows + [donor_row]}, signed)
    assert plan.value is not None
    # 谱系必须全部展开为实测编号，不能出现已签补记编号
    assert all(reading_id.startswith('TR-') for reading_id, _, _ in plan.roots)
    assert max(s for _, _, s in plan.roots) <= 0.5 + 1e-9


def test_stopped_signed_cell_not_borrowable():
    signed = {('PE-02-01', 'par'): {
        'value': 200.0, 'donors': 2, 'nearest_distance': 0.2, 'status': 'stopped',
        'lineage': [['TR-01-01', 'par', 1.0]]}}
    donor_row = _row('PE-02-01', 'mesh30', 20.5, 60.5, None)
    rows = [_row(f'TR-01-{i:02d}', 'mesh30', 22.0 + i * 0.4, 62.0 + i * 0.4, 150.0 + i) for i in range(1, 10)]
    refs = _reference(rows)
    target = _row('PE-03-02', 'mesh30', 20.6, 60.6, None)
    plan = plan_cell(target, 'par', refs, K, MIN_ANCHORS,
                     {'mesh30': refs['mesh30'].rows + [donor_row]}, signed)
    assert 'PE-02-01' not in plan.donor_ids


def test_handover_attaches_observed_ids_and_cumulative_weights():
    # 锚点等距铺开，保证 5 近邻里没有单一实测权重过半
    rows = [_row(f'TR-01-{i:02d}', 'mesh30', 18.0 + i * 1.5, 55.0 + i * 1.5, 100.0 + i * 20)
            for i in range(10)]
    pending = _row('PE-01-09', 'mesh30', 21.0, 58.0, None)
    refs = _reference(rows)
    cells = handover([pending], refs, {'neighbors': K, 'min_anchors': MIN_ANCHORS}, {}, {},
                     {'mesh30': rows})
    cell = cells[0]
    assert cell['source_reading_ids']
    assert cell['cumulative_weights']
    assert max(float(w) for w in cell['cumulative_weights'].split(';')) <= 0.5 + 1e-9
    assert len(cell['source_reading_ids'].split(';')) == len(cell['lineage'])


def test_expand_roots_accumulates_same_observed_across_paths():
    donors = [
        Donor('S1', 'par', 0.1, 1.0, [('A', 'par', 0.5), ('B', 'par', 0.5)]),
        Donor('A', 'par', 0.2, 2.0, None),
    ]
    roots = expand_roots([(0.5, donors[0]), (0.5, donors[1])])
    # A 同时来自直接路径 0.5 和经 S1 的间接路径 0.25
    assert abs(roots[('A', 'par')] - 0.75) < 1e-9
    assert abs(roots[('B', 'par')] - 0.25) < 1e-9
