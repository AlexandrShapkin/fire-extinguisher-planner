"""Translate the reviewed editor snapshot; the installed place command owns verification."""
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory


PROFILE = {'profile_id': 'experimental-A', 'provenance': 'experimental', 'fire_classes': ['A'],
           'device_type': 'extinguisher', 'max_distance_m': 30, 'max_mount_height_m': 1.5, 'rank': '1A'}


def encoded(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def confirm(state, request, fingerprint):
    pv, scale = state.source_preview, state.scale
    if not pv or pv['truncated'] or state.source_error or not scale or not scale['attested'] or not state.rooms or not state.settings_revision:
        raise ValueError('Нужны полный preview, комнаты, подтверждённые масштаб и профиль')
    region = pv['region']; left, top, w, h = (region[k] for k in ('x', 'y', 'w', 'h'))
    # The editor's authoritative SVG viewport is 1000x600.  Mapping through
    # the fitted viewport (rather than fixed pixel offsets) keeps screen,
    # source and metric coordinates stable at every browser size and zoom.
    k = min(936 / w, 536 / h)
    offset_x, offset_y = (1000 - w * k) / 2, (600 - h * k) / 2

    def point(x, y):
        x, y = (x - offset_x) / k, (y - offset_y) / k
        # Only absorb floating point residue at the exact source boundary;
        # this is not a metric or screen-radius acceptance tolerance.
        epsilon = max(w, h) * 1e-9
        if not (-epsilon <= x <= w + epsilon and -epsilon <= y <= h + epsilon):
            raise ValueError('Точка за пределами выбранной области')
        x, y = max(0.0, min(w, x)), max(0.0, min(h, y))
        return [left + x, top + (h - y)]

    source = {'sha256': state.source_sha256, 'revision': state.source_revision, 'format': pv['format'],
              'coordinate_frame': pv['source_frame'], 'page': pv['page'] if pv['format'] == 'pdf' else None,
              'layout': 'Model' if pv['format'] == 'dxf' else None, 'region_id': 'preview', 'bbox': [left, top, left+w, top+h]}
    a, b = point(scale['x1'], scale['y1']), point(scale['x2'], scale['y2'])
    if a == b or scale['distance'] * max(w,h) > 60 * math.dist(a,b):
        raise ValueError('Нулевой отрезок или область больше экспериментального предела 60 м')
    trace = {'schema': 'manual-trace-v1', 'source': source, 'scale': {'start': a, 'end': b,
             'true_length_m': scale['distance'], 'uniform_scale_attested': True}, 'unresolved_loops': []}
    attrs, ids = {}, set()
    for kind in ('room','wall','door','obstacle'):
        items = trace[kind+'s'] = []
        for obj in getattr(state, kind+'s'):
            oid = kind+':'+obj['id']; ids.add(oid); q = obj['geometry']
            if kind in ('wall','door'):
                a,b = point(q['x1'],q['y1']),point(q['x2'],q['y2'])
                if kind == 'wall':
                    shape = {'spans': [[a,b]]}
                else:
                    width = math.dist(a, b)  # trace-v1 uses native units, not metres
                    if obj.get('attributes', {}).get('passability_attested') is not True:
                        raise ValueError(f'Дверь «{obj.get("label") or oid}»: подтвердите проходимость')
                    shape = {'gap_start': a, 'gap_end': b, 'width': width,
                             'passability_attested': True}
            else:
                if kind == 'room' and q.get('points'):
                    points = [point(item[0], item[1]) for item in q['points']]
                    if points[0] != points[-1]:
                        points.append(points[0])
                    holes = []
                    for hole in q.get('holes', []):
                        ring = [point(item[0], item[1]) for item in hole]
                        if ring and ring[0] != ring[-1]:
                            ring.append(ring[0])
                        holes.append(ring)
                    shape = {'shell': points, 'holes': holes}
                else:
                    x,y = point(q['x'],q['y']); X,Y = point(q['x']+q['w'],q['y']+q['h'])
                    if not (X>x and y>Y): raise ValueError('Пустой прямоугольник')
                    shape = {'bbox':[x,Y,X,y]} if kind=='obstacle' else {'shell':[[x,y],[X,y],[X,Y],[x,Y],[x,y]]}
                if kind=='room':
                    fields = obj['attributes']; attrs[oid] = {key: fields.get(key, '').strip() for key in ('category','purpose')}
                    attrs[oid]['fire_classes'] = [fields.get('fire_class', '').strip()]
                    if not all((attrs[oid]['category'], attrs[oid]['purpose'], attrs[oid]['fire_classes'][0])):
                        raise ValueError('Не заполнены атрибуты помещения')
            items.append({'id':oid, **shape})
    if len(ids)>256 or set(request.decisions)!=ids or any(v!='confirm' for v in request.decisions.values()):
        raise ValueError('Подтвердите каждый объект отдельно (не более 256 объектов)')
    text = encoded(trace)
    approval = {k:v for k,v in source.items() if k not in ('sha256','format')}
    approval.update(schema='manual-trace-approval-v1', trace_sha256=hashlib.sha256(text.encode()).hexdigest(),
                    source_sha256=state.source_sha256, reviewer=request.reviewer.strip(), date=date.today().isoformat(),
                    scope_attestation=request.scope.strip(), decisions=dict(request.decisions))
    if not approval['reviewer'] or not approval['scope_attestation']: raise ValueError('Укажите проверяющего и область проверки')
    return {'trace':text,'approval':approval,'attributes':attrs,'profile':PROFILE.copy(),'draft_fingerprint':fingerprint}


def manual_available():
    try:
        from fire_planner.geometry.manual_trace import apply_manual_trace
        from fire_planner.cli.place_command import run_place
        return callable(apply_manual_trace) and callable(run_place)
    except ImportError:
        return False


def execute(confirmation, source):
    approval = confirmation['approval']; digest = approval['source_sha256']; trace = confirmation['trace'].encode()
    if not re.fullmatch('[0-9a-f]{64}',digest) or source.name != digest or hashlib.sha256(trace).hexdigest()!=approval['trace_sha256']:
        raise RuntimeError('MANUAL_BINDING_MISMATCH: снимок изменён')
    if not manual_available():
        raise RuntimeError('MANUAL_CLI_UNAVAILABLE: модуль ручной трассировки не установлен')
    with TemporaryDirectory(prefix='fire-planner-place-') as tmp:
        root = Path(tmp); (root/'trace').write_bytes(trace)
        for name in ('approval','attributes','profile'):
            (root/name).write_text(encoded(confirmation[name]),encoding='utf-8')
        try:
            command = ([sys.executable, '--manual-place-worker'] if getattr(sys, 'frozen', False)
                       else [sys.executable, '-m', 'fire_planner', 'place'])
            run = subprocess.run([*command,str(source.resolve()),'--trace',str(root/'trace'),
                  '--trace-review',str(root/'approval'),'--attributes-json',str(root/'attributes'),'--profile-json',str(root/'profile')],
                  cwd=root, capture_output=True, timeout=30, check=False)
            if run.returncode:
                try: code=json.loads(run.stderr)['code']
                except (ValueError,TypeError,KeyError): code='PLACEMENT_BLOCKED'
                raise RuntimeError(f'{code}: расчёт не подтверждён')
            data=json.loads(run.stdout); report=data['report']; placement=report['placement']
            if not (data['status']=='placement_valid' and data['verification']['valid'] is True and report['verification']['valid'] is True
                    and data['verification']['issues']==[] and data['verification']['compliance_authorized'] is False
                    and placement['uncovered']==[] and placement['selected'] and report['sampled_coverage'] is True
                    and report['experimental_placement'] is True and report['profile']['profile_id']==PROFILE['profile_id']
                    and report['scale']['state']=='CONFIRMED' and report['attributes_applied']==len(confirmation['attributes'])
                    and report['normative_compliance'] is False and report['source']['sha256']==digest
                    and report['source']['trace_sha256']==approval['trace_sha256']):
                raise ValueError('verification')
        except (ValueError,KeyError,TypeError,OSError,subprocess.TimeoutExpired) as exc:
            raise RuntimeError('PLACEMENT_UNVERIFIED: нет подтверждённого отчёта CLI') from exc
    return {'status':'verified','fingerprint':confirmation['draft_fingerprint'],'report':report,'verification':data['verification']}
