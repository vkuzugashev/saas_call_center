# -*- coding: utf-8 -*-
"""Пересоздать контейнер scc-app из свежего образа (код ремапа /admin -> /tenants).

Берёт конфиг запуска старого контейнера (env/binds/ports/network/restart) из
docker inspect, тегирует новый build (services-app) как scc-app, останавливает
старый контейнер и запускает новый с тем же конфигом. Затем проверяет живые
пробы /tenants /admin /tenant/<slug>.
"""
import json
import subprocess
import sys
import time

VAR = r"c:\workspace\saas_call_center\var"


def run(cmd, check=True):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if check and p.returncode != 0:
        print("FAIL:", " ".join(cmd))
        print(p.stderr.strip() or p.stdout.strip())
        sys.exit(1)
    return p.stdout.strip()


def main():
    # image tag 'scc-app' already points at the freshly built image (docker build -t scc-app).
    info = json.loads(run(["docker", "inspect", "scc-app"]))
    cfg = info[0]
    env_lines = cfg["Config"]["Env"]
    with open(VAR + r"\scc_app.env", "w", encoding="utf-8") as f:
        for line in env_lines:
            f.write(line + "\n")
    binds = cfg["HostConfig"]["Binds"] or []
    ports = cfg["HostConfig"]["PortBindings"] or {}
    net = cfg["HostConfig"]["NetworkMode"] or "scc_default"
    restart = cfg["HostConfig"]["RestartPolicy"]["Name"] or "unless-stopped"
    wd = cfg["Config"]["WorkingDir"] or "/app"
    cmd = cfg["Config"]["Cmd"] or ["python", "-u", "./app.py"]
    img = cfg["Config"]["Image"]

    run(["docker", "stop", "scc-app"])
    run(["docker", "rm", "scc-app"])
    argv = ["docker", "run", "-d", "--name", "scc-app", "--restart", restart,
            "--network", net, "-w", wd, "--env-file", VAR + r"\scc_app.env"]
    for b in binds:
        argv += ["-v", b]
    for cport, hostlist in ports.items():
        for h in hostlist:
            hp = h.get("HostPort")
            hi = h.get("HostIp", "")
            if hi:
                argv += ["-p", "%s:%s:%s" % (hi, hp, cport.split("/")[0])]
            else:
                argv += ["-p", "%s:%s" % (hp, cport.split("/")[0])]
    argv += [img] + cmd
    cid = run(argv)
    print("new container:", cid[:12])

    time.sleep(15)
    out = run(["docker", "ps", "--filter", "name=scc-app", "--format", "{{.Status}}"], check=False)
    print("scc-app status:", out)

    def probe(path):
        p = subprocess.run(["curl.exe", "-s", "-o", "NUL", "-w", "%{http_code}", "http://localhost:5000" + path],
                           capture_output=True, text=True)
        return p.stdout.strip()

    print("live /tenants (unauth) ->", probe("/tenants"))
    h = subprocess.run(["curl.exe", "-s", "-i", "http://localhost:5000/admin"], capture_output=True, text=True)
    loc = [l for l in h.stdout.splitlines() if l.lower().startswith("location:")]
    print("live /admin ->", loc[0].strip() if loc else h.stdout.splitlines()[:1])


if __name__ == "__main__":
    main()