"""Preview-only end-to-end timings, including onefile unpacking/startup."""
from pathlib import Path
import csv
import json
import subprocess
import time
from fits_quality import fingerprint, is_fits


def main():
    source = Path(__file__).resolve().parent
    root = source.parent
    folder = root/'测试Fits文件'
    output = source/'_benchmark_executable'
    before = {p.name:fingerprint(p) for p in folder.iterdir() if is_fits(p)}
    results, reference = {}, None
    for label, exe in [('v1_serial', source/'_baseline_v1/FITS星点筛选器.exe'),
                       ('v1_1_auto', root/'FITS星点筛选器/FITS星点筛选器.exe')]:
        destination = output/label
        destination.mkdir(parents=True,exist_ok=True)
        started = time.perf_counter()
        print('BEGIN '+label,flush=True)
        p = subprocess.run([str(exe),str(folder),'--preview','--output',str(destination),'--no-pause'],
                           capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=300)
        elapsed = time.perf_counter()-started
        (destination/'console.txt').write_text(p.stdout+'\n'+p.stderr,encoding='utf-8')
        assert p.returncode == 0, p.stdout+p.stderr
        report = max(destination.glob('*.csv'),key=lambda p:p.stat().st_mtime_ns)
        with report.open(encoding='utf-8-sig',newline='') as f:
            rows = list(csv.DictReader(f))
        comparable = [{k:v for k,v in r.items() if k not in ('耗时秒','检测候选总数')} for r in rows]
        if reference is None:
            reference = comparable
        assert comparable == reference, 'Quality measurement or filename mismatch'
        results[label] = dict(seconds=round(elapsed,3),count=len(rows),quality_metrics_csv_exact_match=True,
                              report=str(report),console=str(destination/'console.txt'))
        print(json.dumps(results[label],ensure_ascii=False),flush=True)
    assert before == {p.name:fingerprint(p) for p in folder.iterdir() if is_fits(p)}
    results['original_files_unchanged'] = True
    (output/'results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print('PASS',flush=True)


if __name__ == '__main__':
    main()
