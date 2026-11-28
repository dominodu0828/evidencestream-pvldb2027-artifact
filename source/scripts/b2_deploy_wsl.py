"""B2 deployment inside WSL2+Ubuntu — run AFTER the authorized reboot (STATUS top section).

Staged and idempotent; each stage records evidence to runs/b2_deploy_wsl_<ts>/.
Stages:
  1 wsl_check    - WSL installed, Ubuntu registered, root command execution works
  2 docker       - docker.io installed inside Ubuntu, dockerd running
  3 feldera_pull - latest stable Feldera release tag resolved from GitHub API,
                   image pulled, digest recorded (contract §9 version pinning)
  4 feldera_run  - container started with 8080 published, HTTP health check

No research engine is run here; this only prepares the runtime. Run:
    python scripts/b2_deploy_wsl.py
"""
import datetime, json, pathlib, subprocess, sys, urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUN = ROOT / 'runs' / ('b2_deploy_wsl_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
RUN.mkdir(parents=True)
DISTRO = 'Ubuntu'
W = ['wsl', '-d', DISTRO, '-u', 'root']


def run(cmd, timeout=300, capture=True):
    r = subprocess.run(cmd, capture_output=capture, text=True, timeout=timeout)
    return r


def sh_in_ubuntu(script, timeout=600):
    return run(W + ['--', 'bash', '-lc', script], timeout=timeout)


stages, failures = [], []

def stage(name, fn):
    print(f'[{name}] ...', flush=True)
    try:
        detail = fn()
        stages.append({'stage': name, 'status': 'OK', 'detail': detail})
        print(f'[{name}] OK: {json.dumps(detail)[:300]}', flush=True)
    except Exception as ex:
        detail = {'error': f'{type(ex).__name__}: {ex}'}
        stages.append({'stage': name, 'status': 'FAILED', 'detail': detail})
        failures.append(name)
        print(f'[{name}] FAILED: {detail["error"][:400]}', flush=True)
        return False
    return True


def s1_wsl_check():
    r = run(['wsl', '-l', '-v'], timeout=60)
    listing = (r.stdout or '').replace('\x00', '')
    if 'Ubuntu' not in listing:
        raise RuntimeError(f'Ubuntu not registered; wsl -l -v output: {listing[:300]!r}')
    r2 = run(W + ['--', 'echo', 'wsl-root-ok'], timeout=120)
    if r2.returncode != 0 or 'wsl-root-ok' not in (r2.stdout or ''):
        raise RuntimeError(f'root execution failed: rc={r2.returncode} out={r2.stdout[:200]!r} '
                           f'err={r2.stderr[:300]!r}; if the distro is waiting for first-time '
                           f'user setup, open it once interactively or run: wsl -d Ubuntu '
                           f'-u root --user root')
    return {'distro': DISTRO, 'root_exec': True, 'listing': listing[:200]}


def s2_docker():
    r = sh_in_ubuntu('docker --version')
    if r.returncode != 0:
        print('[docker] installing docker.io inside Ubuntu (apt)...', flush=True)
        r = sh_in_ubuntu('export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && '
                         'apt-get install -y -qq docker.io >/dev/null 2>&1; docker --version',
                         timeout=1200)
    if r.returncode != 0:
        raise RuntimeError('docker.io install/version check failed: ' + (r.stderr or '')[:400])
    r = sh_in_ubuntu('service docker start >/dev/null 2>&1; sleep 2; docker info >/dev/null 2>&1 '
                     '&& echo docker-running')
    if 'docker-running' not in (r.stdout or ''):
        raise RuntimeError('dockerd did not start: ' + (r.stderr or r.stdout or '')[:400])
    ver = sh_in_ubuntu('docker --version').stdout.strip()
    return {'docker_version': ver, 'runtime': 'docker.io inside WSL2 Ubuntu (no Docker Desktop)'}


def s3_feldera_pull():
    req = urllib.request.Request('https://api.github.com/repos/feldera/feldera/releases/latest',
                                 headers={'User-Agent': 'evidencestream-b2-deploy'})
    with urllib.request.urlopen(req, timeout=60) as resp:
        release = json.loads(resp.read().decode())
    tag = release['tag_name']
    if tag.startswith('v'):
        tag = tag[1:]
    image = f'ghcr.io/feldera/feldera:{tag}'
    r = sh_in_ubuntu(f'docker pull {image}', timeout=1800)
    if r.returncode != 0:
        raise RuntimeError(f'pull failed for {image}: ' + (r.stderr or r.stdout or '')[-500:])
    d = sh_in_ubuntu(f'docker inspect --format "{{{{.Image}}}}" {image}').stdout.strip()
    dg = sh_in_ubuntu(f'docker image inspect {image} --format "{{{{index .RepoDigests 0}}}}"').stdout.strip()
    return {'release_tag': tag, 'image': image, 'image_id': d, 'repo_digest': dg,
            'release_published_at': release.get('published_at')}


def s4_feldera_run():
    r = sh_in_ubuntu('docker ps --format "{{.Names}}"')
    if 'feldera' not in (r.stdout or ''):
        tag_line = [s for s in stages if s['stage'] == 'feldera_pull']
        image = json.loads(tag_line[0]['detail'] and json.dumps(json.loads(json.dumps(
            [s for s in stages if s['stage'] == 'feldera_pull'][0]['detail']))))['image']
        sh_in_ubuntu(f'docker rm -f feldera >/dev/null 2>&1; '
                     f'docker run -d --name feldera -p 8080:8080 {image}', timeout=600)
    health = None
    for _ in range(30):
        try:
            with urllib.request.urlopen('http://127.0.0.1:8080/v0/config', timeout=5) as resp:
                health = {'http_status': resp.status, 'body_head': resp.read(300).decode(errors='replace')}
            break
        except Exception as ex:
            health = {'error': f'{type(ex).__name__}: {str(ex)[:150]}'}
            import time
            time.sleep(2)
    if not health or health.get('http_status') != 200:
        raise RuntimeError(f'Feldera HTTP health check failed: {health}')
    return {'container': 'feldera', 'port': 8080, 'health': health,
            'note': 'HTTP reception is only input_accept_ack; derived_visible_ack requires the '
                    'barrier mechanism pinned per contract §2'}


stage('1_wsl_check', s1_wsl_check) and \
    stage('2_docker', s2_docker) and \
    stage('3_feldera_pull', s3_feldera_pull) and \
    stage('4_feldera_run', s4_feldera_run)

record = {'created_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
          'distro': DISTRO, 'stages': stages, 'failures': failures,
          'next_steps': ('implement src/feldera_program.sql + src/feldera_adapter.py per '
                         'B2_ADAPTER_CONTRACT.md, then tests/verify_b2_fixtures.py --adapter'),
          'b2_status_after': 'RUNTIME_READY' if not failures else 'DEPLOY_INCOMPLETE'}
(RUN / 'deployment.json').write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                     encoding='utf-8')
print(json.dumps({'run': str(RUN), 'failures': failures,
                  'b2_status_after': record['b2_status_after']}))
sys.exit(1 if failures else 0)
