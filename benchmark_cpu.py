"""Read-only comparison against saved v1.0 on the user's 28 sample frames."""
import importlib.util
import json
from pathlib import Path
import sys
import time
import fits_quality as fq
from cpu_parallel import available_cpus, available_memory


def main():
    source = Path(__file__).resolve().parent
    samples = source.parent/'测试Fits文件'
    output = source/'_benchmark_cpu'
    output.mkdir(exist_ok=True)
    paths = sorted(p for p in samples.iterdir() if fq.is_fits(p))
    before = {p.name: fq.fingerprint(p) for p in paths}
    spec = importlib.util.spec_from_file_location('baseline_v1', source/'_baseline_v1/fits_quality.py')
    old = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = old
    spec.loader.exec_module(old)
    results, reference = {}, None
    for label, module, options in [('v1_serial', old, {}), ('v1_1_auto', fq, {'workers':0}),
                                   ('v1_1_four', fq, {'workers':4})]:
        print(f'BEGIN {label}', flush=True)
        logs = []
        started = time.perf_counter()
        report, rows = module.analyze_folder(samples, module.Config(), preview=True,
                                             output=output/label, log=logs.append, **options)
        elapsed = time.perf_counter()-started
        comparable = [{k:v for k,v in r.items() if k not in ('seconds','detected')} for r in rows]
        if reference is None:
            reference = comparable
            reference_counts = [r['detected'] for r in rows]
        assert comparable == reference, f'Measurement mismatch: {label}'
        results[label] = dict(seconds=round(elapsed,3), count=len(rows), exact_match=True,
                              candidate_count_max_delta=max(abs(r['detected']-n) for r,n in zip(rows,reference_counts)),
                              report=str(report), concurrency=logs[0])
        print(json.dumps(results[label],ensure_ascii=False),flush=True)
    assert before == {p.name: fq.fingerprint(p) for p in samples.iterdir() if fq.is_fits(p)}
    results['host'] = dict(logical_cpus=available_cpus(), available_memory_bytes=available_memory())
    results['original_files_unchanged'] = True
    (output/'results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print('PASS: exact quality measurements (candidate totals excepted) and unchanged original files',flush=True)


if __name__ == '__main__':
    main()
