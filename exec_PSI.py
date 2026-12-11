#!/usr/bin/env python3
import argparse
import csv
import fcntl
import hashlib
import itertools
import json
import math
import os
import secrets
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
G4BL = os.environ.get('G4BL', '/data/sdd/G4beamline-3.06/bin/g4bl')
INPUT = BASE / 'input/PSI_test.in'
OUT = BASE / 'runs'

DEFAULT = dict(
    particle='mu-', nevent=1000000, physics_list='QGSP_BERT',
    bmom=30.0, bsigmaP=0.51, bsigmaX=10.0, bsigmaY=10.0,
    bsigmaXp=0.030, bsigmaYp=0.030, beam_x=0.0, beam_y=0.0,
    beam_z=-451.0, world_material='AIR', beam_rate_Hz=30000.0,
    beam_window_on=1, beam_window_r=25.0, beam_window_t=0.05,
    beam_window_z=-450.0,
    scinti1_on=1, scinti_size=50.0, scinti1_t=3.0, scinti1_z=-430.0,
    chamber_on=1, chamber_r=110.0, chamber_l=800.0, chamber_t=3.0,
    chamber_material='STAINLESS-STEEL', vac_window_r=25.0,
    vac_window_t=0.1, exit_port_r=50.0,
    shield_on=1, shield_size=100.0, shield_t=2.0, shield_window_r=30.0,
    shield_al_t=0.01, shield_mylar_t=0.002, shield_coating_t=0.0002,
    target_on=1, target_material='Al', target_w=40.0, target_h=40.0,
    target_t=0.5, monitor_r=45.0,
    vd_r=15.0, vd_t=5.0, vd_x=100.0, vd_z=10.0,
    ssb_r=6.0, ssb_thin_t=0.025, ssb_thick_t=0.150,
    ssb_x=-25.0, ssb_z=30.0, ssb_angle=-35.0, ssb_gap=0.2,
    decay_scinti_t=3.0, decay_x=20.0, scinti2_z=420.0, scinti3_z=440.0,
)


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


@contextmanager
def locked(out):
    out.mkdir(parents=True, exist_ok=True)
    with (out / '.lock').open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def read_rows(out):
    path = out / 'runs.csv'
    if not path.exists():
        return []
    with path.open(newline='') as f:
        return list(csv.DictReader(f))


def write_rows(out, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with tempfile.NamedTemporaryFile(mode='w', newline='', dir=out, delete=False) as f:
        tmp = Path(f.name)
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, out / 'runs.csv')


def update(out, runnumber, **changes):
    with locked(out):
        rows = read_rows(out)
        row = next(r for r in rows if int(r['runnumber']) == runnumber)
        row.update(changes)
        write_rows(out, rows)
        folder = out / f'run{runnumber:06d}'
        record_path = folder / 'parameters.json'
        record = json.loads(record_path.read_text())
        record.update(changes)
        record_path.write_text(json.dumps(record, indent=2) + '\n')


def parameters(overrides):
    unknown = set(overrides) - set(DEFAULT)
    if unknown:
        raise ValueError(f'Unknown parameters: {sorted(unknown)}')
    p = {**DEFAULT, **overrides}
    if type(p['nevent']) is not int or p['nevent'] < 1:
        raise ValueError('nevent must be a positive integer')
    for key, value in p.items():
        if isinstance(value, (int, float)) and not math.isfinite(value):
            raise ValueError(f'Non-finite parameter: {key}')
        if isinstance(value, str) and (not value or any(c.isspace() for c in value) or '$' in value):
            raise ValueError(f'Invalid parameter: {key}')
        if key.endswith('_on') and value not in (0, 1):
            raise ValueError(f'{key} must be 0 or 1')
    if p['bmom'] <= 0 or any(p[k] < 0 for k in ('bsigmaP', 'bsigmaX', 'bsigmaY', 'bsigmaXp', 'bsigmaYp')):
        raise ValueError('Invalid Gaussian beam')
    if p['shield_on'] and p['target_on'] and max(p['target_w'], p['target_h']) >= p['shield_size'] - 2*p['shield_t']:
        raise ValueError('Target does not fit inside shield')
    if p['chamber_on'] and p['target_on'] and math.hypot(p['target_w']/2, p['target_h']/2) >= p['chamber_r']:
        raise ValueError('Target does not fit inside chamber')
    if p['chamber_on'] and math.hypot(abs(p['vd_x']) + p['vd_t']/2, p['vd_r']) >= p['chamber_r']:
        raise ValueError('VD does not fit inside chamber')
    d = (p['ssb_thin_t'] + p['ssb_thick_t'])/2 + p['ssb_gap']
    a = math.radians(p['ssb_angle'])
    p['ssb2_x'] = p['ssb_x'] + d*math.sin(a)
    p['ssb2_z'] = p['ssb_z'] + d*math.cos(a)
    return p


def reserve(p, out, label, seed, input_path, dry_run):
    template = input_path.read_text()
    if seed is not None and (type(seed) is not int or not 1 <= seed <= 899999999):
        raise ValueError('seed must be an integer in [1, 899999999]')
    with locked(out):
        rows = read_rows(out)
        occupied = [int(d.name[3:]) for d in out.glob('run[0-9]*') if d.is_dir() and d.name[3:].isdigit()]
        number = max([0] + occupied + [int(r['runnumber']) for r in rows]) + 1
        tag = f'run{number:06d}'
        folder = out / tag
        folder.mkdir()
        if seed is None:
            used = {int(r['seed']) for r in rows if r.get('seed')}
            seed = secrets.randbelow(899999999) + 1
            while seed in used:
                seed = secrets.randbelow(899999999) + 1
        if type(seed) is not int or not 1 <= seed <= 899999999:
            raise ValueError('seed must be an integer in [1, 899999999]')
        values = dict(p, seed=seed, output=tag)
        header = '\n'.join(f'param {k}={v}' for k, v in values.items())
        parent = 'parent=ChamberVac' if p['chamber_on'] else ''
        macro = header + '\n\n' + template.replace('@PARENT@', parent)
        (folder / 'input.in').write_text(macro)
        row = dict(runnumber=number, label=label, status='DRY_RUN' if dry_run else 'QUEUED',
                   created_utc=now(), started_utc='', finished_utc='', returncode='',
                   rootfile=f'{tag}/{tag}.root', logfile=f'{tag}/g4bl.log',
                   inputfile=f'{tag}/input.in', source_input=str(input_path),
                   input_sha256=hashlib.sha256(macro.encode()).hexdigest(),
                   executable=G4BL, error='', **values)
        rows.append(row)
        write_rows(out, rows)
        (folder / 'parameters.json').write_text(json.dumps(row, indent=2) + '\n')
    return number, folder, tag


def run(label='nominal', seed=None, dry_run=False, out=OUT, input_path=INPUT, **overrides):
    out, input_path = Path(out).resolve(), Path(input_path).resolve()
    p = parameters(overrides)
    number, folder, tag = reserve(p, out, label, seed, input_path, dry_run)
    print(f'{tag}: {label}', flush=True)
    if dry_run:
        return number
    update(out, number, status='RUNNING', started_utc=now())
    code, error = '', ''
    try:
        with (folder / 'g4bl.log').open('w') as log:
            result = subprocess.run([G4BL, 'input.in'], cwd=folder,
                                    stdout=log, stderr=subprocess.STDOUT)
        code = result.returncode
        root = folder / f'{tag}.root'
        status = 'DONE' if code == 0 and root.is_file() and root.stat().st_size else 'FAILED'
        if status == 'FAILED':
            error = 'Nonzero exit or missing/empty ROOT file'
    except BaseException as e:
        status = 'INTERRUPTED' if isinstance(e, KeyboardInterrupt) else 'FAILED'
        error = repr(e)
        raise
    finally:
        update(out, number, status=status, finished_utc=now(), returncode=code, error=error)
    if status != 'DONE':
        raise RuntimeError(f'{tag}: {error}; see {folder / "g4bl.log"}')
    return number


def scan(grid, fixed=None, jobs=1, **options):
    fixed = fixed or {}
    cases = [{**fixed, **dict(zip(grid, values))} for values in itertools.product(*grid.values())]
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return list(pool.map(lambda p: run(**options, **p), cases))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--jobs', type=int, default=1)
    parser.add_argument('--mode', choices=['nominal', 'beam', 't0', 'geometry', 'vd'], default='nominal')
    parser.add_argument('--nevent', type=int, default=DEFAULT['nevent'])
    args = parser.parse_args()
    options = dict(dry_run=args.dry_run, label=args.mode)
    fixed = dict(nevent=args.nevent)
    grids = {
        'nominal': {},
        't0': dict(scinti1_t=[0.1, 0.2, 0.5, 1.0, 3.0]),
        'geometry': dict(shield_on=[0, 1], chamber_on=[0, 1]),
        'vd': dict(vd_x=[70, 100]),
    }
    if args.mode == 'beam':
        cases = [dict(fixed, bmom=p, bsigmaXp=a, bsigmaYp=a)
                 for p, a in itertools.product([28, 30, 32], [0.01, 0.03, 0.05])]
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            list(pool.map(lambda p: run(**options, **p), cases))
    else:
        scan(grids[args.mode], fixed=fixed, jobs=args.jobs, **options)


if __name__ == '__main__':
    main()
