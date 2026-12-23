import os, random, shutil, statistics, tempfile, time
from pathlib import Path

OPERATIONS = {'create':'Создание','read':'Чтение','write':'Запись','delete':'Удаление','search':'Линейный поиск','exists':'Проверка существования','stat':'Метаданные','list':'Перечисление','rename':'Переименование'}

def run(counts, size, repeats, operations, layout='flat', root=None, series=5, warmups=10, seed=42):
    if not counts or len(counts)>8 or any(not 1<=n<=100000 for n in counts): raise ValueError('Количество объектов: 1–100000, до 8 значений')
    if not 1<=size<=1048576 or not 3<=repeats<=1000: raise ValueError('Размер: 1–1048576 байт; повторения: 3–1000')
    if max(counts)*size>512*1024**2: raise ValueError('Объём тестовых данных не должен превышать 512 МиБ')
    if not operations or any(o not in OPERATIONS for o in operations) or layout not in ('flat','tree'): raise ValueError('Некорректные операции или структура')
    if not 2<=series<=10 or not 1<=warmups<=50: raise ValueError("Серии: 2–10; прогрев: 1–50")
    root=Path(root or tempfile.gettempdir()); root.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(root).free < max(counts)*size+128*1024**2: raise ValueError('Недостаточно свободного места')
    payload=random.Random(42).randbytes(size); rng=random.Random(seed); results=[]
    all_samples={(n,o):[] for n in set(counts) for o in operations}
    series_medians={(n,o):[] for n in set(counts) for o in operations}
    schedule=[]
    for _ in range(series):
        order=sorted(set(counts)); rng.shuffle(order); schedule.extend(order)
    for n in schedule:
        with tempfile.TemporaryDirectory(prefix='fsbench_',dir=root) as tmp:
            base=Path(tmp); paths=[]
            for i in range(n):
                parent=base if layout=='flat' else base/f'd_{i//1000:05d}'
                parent.mkdir(exist_ok=True); p=parent/f'f_{i:07d}.bin'; p.write_bytes(payload); paths.append(p)
            samples={o:[] for o in operations}
            for _ in range(repeats+warmups):
                order=list(operations); rng.shuffle(order)
                for op in order:
                    p=rng.choice(paths); extra=p.parent/'probe.tmp'; moved=p.with_suffix('.renamed')
                    if op=='delete': extra.write_bytes(payload)
                    def action():
                        if op=='create': extra.touch(exist_ok=False)
                        elif op=='read': p.read_bytes()
                        elif op=='write': p.write_bytes(payload)
                        elif op=='delete': extra.unlink()
                        elif op=='exists': p.exists()
                        elif op=='stat': p.stat()
                        elif op=='rename': p.rename(moved)
                        elif op=='list':
                            for _, dirs, files in os.walk(base): len(dirs)+len(files)
                        elif op=='search':
                            for _, _, files in os.walk(base):
                                if p.name in files: break
                    start=time.perf_counter_ns(); action(); elapsed=(time.perf_counter_ns()-start)/1000
                    if op=='create': extra.unlink()
                    if op=='rename': moved.rename(p)
                    if _ >= warmups: samples[op].append(elapsed)
            for op, values in samples.items():
                all_samples[n,op].extend(values)
                series_medians[n,op].append(statistics.median(values))
    # Student t interval for the mean of independent series medians (approximate).
    critical={2:12.706,3:4.303,4:3.182,5:2.776,6:2.571,7:2.447,8:2.365,9:2.306,10:2.262}[series]
    for (n,op), values in sorted(all_samples.items()):
        medians=series_medians[n,op]
        center=statistics.mean(medians)
        margin=critical*statistics.stdev(medians)/series**0.5
        results.append(dict(count=n,operation=op,label=OPERATIONS[op],mean=statistics.mean(values),median=statistics.median(values),minimum=min(values),maximum=max(values),std=statistics.pstdev(values),samples=values,series_medians=medians,series_mean=center,ci_low=max(0,center-margin),ci_high=center+margin))
    baseline={r['operation']:r['median'] for r in results if r['count']==min(counts)}
    for r in results: r['ratio']=r['median']/baseline[r['operation']] if baseline[r['operation']] else None
    return results
