"""Assemble results/FIRST_BASELINE_TABLE.md from the completed bench run.

Every number cites its run directory; B2 rows stay PENDING. Percentile cells
report the median over the 5 effective repeats of that repeat's p50/p95/p99.
"""
import csv, json, pathlib, statistics, sys, datetime

ROOT = pathlib.Path(__file__).resolve().parents[1]
run = pathlib.Path(sys.argv[1])
rows = list(csv.DictReader((run / 'bench.csv').open(encoding='utf-8')))
manifest = json.loads((run / 'run_manifest.json').read_text(encoding='utf-8'))
corr = json.loads((ROOT / 'results' / 'latest_correctness.json').read_text())
corr_manifest = json.loads((pathlib.Path(corr['run']) / 'run_manifest.json').read_text(encoding='utf-8'))
scenarios = sorted({r['scenario'] for r in rows if r.get('scenario')})
methods = [('B0_full_sql', 'B0 持久化全量 SQL'), ('B1_indexed_partition', 'B1 索引分区重算'),
           ('B2_feldera', 'B2 Feldera'), ('C_delta', 'C 差分候选')]

def agg(scenario, method):
    rs = [r for r in rows if r['scenario'] == scenario and r['method'] == method
          and r.get('warmup') == '0']
    if not rs:
        return None
    def med(field):
        vals = [float(r[field]) for r in rs if r.get(field) not in (None, '', 'None')]
        return statistics.median(vals) if vals else None
    def updp(p):
        return med(f'update_{p}_ms')
    def readp(p):
        return med(f'read_{p}_ms')
    def tri(fx):
        return ' / '.join('待测' if fx(p) is None else f'{fx(p):.3g}' for p in ('p50', 'p95', 'p99'))
    return dict(upd=tri(updp), read=tri(readp),
                e2e=med('e2e_ms'), setup=med('setup_ms'), recovery=med('recovery_ms'),
                peak=med('peak_memory_bytes'), bytes_closed=med('db_bytes_closed'),
                output=rs[0].get('output_bytes'), events=rs[0].get('events'),
                reads=rs[0].get('reads'), repeats=len(rs),
                recovery_ok=all(r['recovery_output_ok'] == 'True' for r in rs))

def fmt(x, unit='ms'):
    if x is None: return '待测'
    if unit == 'B':
        return f'{x/1e6:.1f}MB' if x >= 1e6 else f'{x/1e3:.1f}KB'
    if x >= 1000: return f'{x:,.0f}{unit}'
    return f'{x:.3g}{unit}' if unit else f'{x:.3g}'

lines = ['# FIRST_BASELINE_TABLE — 首张四方正确性/成本表（Gate B）',
         '',
         f'生成：{datetime.datetime.now().isoformat(timespec="seconds")}；bench run：`{run.name}`；'
         f'正确性 run：`{pathlib.Path(corr["run"]).name}`（{corr_manifest["checks"]} 条检查，'
         f'{corr_manifest["mismatches"]} 差异，方法 {", ".join(corr_manifest["methods"]["three_way"])}）。',
         '',
         f'协议：`experiments/BENCH_PROTOCOL_V1.md`（SHA-256 前 16 位 `{manifest["protocol_sha256"][:16]}`）；'
         f'耐久制度 D1（每事件 WAL+FULL 提交）；每负载每方法 1 暖机 + {5} 有效重复，方法轮转交错，'
         '独立子进程 + 全新数据库；update/read 单位 ms（中位数的中位数）；峰值内存为 10ms 采样下界。',
         '',
         '**B2 状态：PENDING — 本机无 Docker/WSL，Feldera 无法运行；所有 B2 格为待测，不得以任何自写循环替代。'
         '因此 Gate B 尚未完成，四方性能结论不成立。**',
         '']
for sc in scenarios:
    lines.append(f'## 场景 {sc}')
    lines.append('')
    wl = json.loads((ROOT / 'experiments' / 'bench_workloads_v1' / f'{sc}.json').read_text())
    fan = wl['stats']['reverse_membership_fanout']
    lines.append(f"事件数 {wl['stats']['arrivals']}（初始 {wl['stats']['initial']} + 合成修订 "
                 f"{wl['stats']['synthetic']}，比例 {wl['stats']['revision_mix']}）；"
                 f"查询数 {fan['query_count']}；实际反向成员扇出 mean/p95/max = "
                 f"{fan['mean']}/{fan['p95']}/{fan['max']}；读取调度："
                 f"{'每 16 事件' if sc.endswith('_r16') else '每事件'}。")
    lines.append('')
    lines.append('| 方法 | 全输出正确性 | 冷启动 setup | update p50/p95/p99 | read p50/p95/p99 | E2E | 峰值 RAM | 持久化 bytes(关) | 恢复 |')
    lines.append('|---|---|---|---|---|---|---|---|---|')
    for m, label in methods:
        a = agg(sc, m)
        if m == 'B2_feldera':
            lines.append(f'| {label} | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING |')
        else:
            corr_note = f'{"0 差异" if corr_manifest["mismatches"] == 0 else "见 correctness run"}（B3 覆盖）'
            lines.append(f'| {label} | {corr_note} | {fmt(a["setup"])} | {a["upd"]} | {a["read"]} | '
                         f'{fmt(a["e2e"])} | {fmt(a["peak"], "B")} | {fmt(a["bytes_closed"], "B")} | '
                         f'{"一致" if a["recovery_ok"] else "不一致!"}（{fmt(a["recovery"])}） |')
    lines.append('')
lines.append('## 读法限制')
lines.append('')
lines.append('- ≤256 格、≤640 抵达的小负载结论；微秒差异受语言/接口/序列化常数影响，'
             '不构成算法优越性声明（§10）。')
lines.append('- B2 缺席：四方成本与倍速结论不成立；三方数字只用于定位候选与基线的量级差异。')
lines.append('- 每数字可追溯：bench.csv 行级数据在 `' + run.name + '/bench.csv`；'
             '聚合在 summary.json；闭合检查 closure_check.json；工作负载哈希在 '
             'experiments/bench_workloads_v1/manifest.json。')
lines.append('- 断电恢复未测；进程异常退出恢复由正确性 run 的 crash_recovery 检查单独覆盖。')
out = ROOT / 'results' / 'FIRST_BASELINE_TABLE.md'
out.write_text('\n'.join(lines), encoding='utf-8')
print(json.dumps(dict(written=str(out), scenarios=len(scenarios))))
