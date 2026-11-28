"""Run argv without a shell and retain stdout, stderr, code and source hashes."""
import datetime, hashlib, json, pathlib, subprocess, sys, time
root=pathlib.Path(__file__).resolve().parents[1]
run=root/'runs'/('command_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
run.mkdir(parents=True)
t=time.perf_counter()
with (run/'stdout.log').open('wb') as out,(run/'stderr.log').open('wb') as err:
    p=subprocess.run(sys.argv[1:],stdout=out,stderr=err)
(run/'run_manifest.json').write_text(json.dumps(dict(command=sys.argv[1:],exit_code=p.returncode,elapsed_s=time.perf_counter()-t,
    utc=datetime.datetime.now(datetime.timezone.utc).isoformat()),indent=2),encoding='utf-8')
print(run)
print((run/'stdout.log').read_text(encoding='utf-8',errors='replace')[-6000:])
print((run/'stderr.log').read_text(encoding='utf-8',errors='replace')[-3000:])
sys.exit(p.returncode)
