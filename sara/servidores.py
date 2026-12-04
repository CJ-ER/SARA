"""AUDITORÍA DE SERVIDORES: recogida de datos por SSH para que SARA audite la seguridad de un servidor.

Cómo funciona:
- SARA (no las IA) se conecta por SSH con la clave que configure el responsable y ejecuta un
  catálogo amplio de comandos de solo lectura en una única sesión (`bash -s`).
- En las rondas de investigación, cada IA puede pedir comandos adicionales para profundizar.
  Solo se ejecutan los que pasan `validar_comando`: programas de una lista permitida, sin
  redirecciones, sin encadenar órdenes y sin leer ficheros con secretos. Los demás se rechazan
  y quedan anotados.
- Toda salida pasa por `redactar` antes de llegar a ningún modelo: se ocultan contraseñas,
  tokens y claves privadas.

Los servidores se guardan en data/servidores.json (data/ no se sube a ningún repositorio).
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import threading
from pathlib import Path

from .util import ahora_iso, nuevo_id

MAX_SALIDA = 12000          # caracteres por comando que se guardan
TIMEOUT_COMANDO = 90        # segundos por comando dentro del servidor
TIMEOUT_SESION = 900        # segundos para toda una sesión SSH

# ---------------------------------------------------------------------------- catálogo
# (área, título, comando, necesita_root). Todos son de solo lectura.
CATALOGO: list[tuple[str, str, str, bool]] = [
    # Sistema
    ("sistema", "Sistema operativo", "cat /etc/os-release; uname -a", False),
    ("sistema", "Tiempo encendido y carga", "uptime", False),
    ("sistema", "Usuario de la auditoría", "id; sudo -n -l 2>&1 | head -20", False),
    ("sistema", "Disco y memoria", "df -hT -x tmpfs -x devtmpfs; free -h", False),
    ("sistema", "Servicios con fallos", "systemctl --failed --no-pager", False),
    ("sistema", "Hora y sincronización", "timedatectl show 2>/dev/null || date", False),
    ("sistema", "Reinicio pendiente", "ls -l /var/run/reboot-required* 2>/dev/null || echo 'No hay reinicio pendiente'", False),
    # Actualizaciones
    ("actualizaciones", "Paquetes con actualización disponible", "apt list --upgradable 2>/dev/null", False),
    ("actualizaciones", "Actualizaciones automáticas",
     "systemctl is-enabled unattended-upgrades 2>&1; cat /etc/apt/apt.conf.d/20auto-upgrades 2>&1", False),
    ("actualizaciones", "Vulnerabilidades conocidas (debsecan)",
     "command -v debsecan >/dev/null && debsecan --format detail 2>/dev/null | head -150 || echo 'debsecan no está instalado'", False),
    ("actualizaciones", "Servicios que necesitan reinicio", "command -v needrestart >/dev/null && needrestart -b 2>&1 || echo 'needrestart no está instalado'", True),
    ("actualizaciones", "Qué instalan las actualizaciones automáticas",
     "grep -Ev '^\\s*(//|$)' /etc/apt/apt.conf.d/50unattended-upgrades 2>&1 | head -60", False),
    ("actualizaciones", "Ubuntu Pro y parches extendidos", "command -v pro >/dev/null && pro status 2>&1 | head -30 || echo 'pro no está disponible'", False),
    ("actualizaciones", "Paquetes instalados", "dpkg-query -W -f='${Package} ${Version}\\n' 2>/dev/null", False),
    # Red
    ("red", "Puertos a la escucha", "ss -tulpn", True),
    ("red", "Interfaces y rutas", "ip -br addr; ip route", False),
    ("red", "DNS", "cat /etc/resolv.conf", False),
    ("red", "Tailscale", "command -v tailscale >/dev/null && tailscale status 2>&1 | head -40 || echo 'Tailscale no está instalado'", False),
    ("red", "Qué publica Tailscale (serve y funnel)",
     "command -v tailscale >/dev/null && { tailscale serve status 2>&1 | head -30; tailscale funnel status 2>&1 | head -30; } || echo 'Tailscale no está instalado'", True),
    ("red", "Parámetros de red y kernel",
     "sysctl net.ipv4.ip_forward net.ipv4.conf.all.rp_filter net.ipv4.tcp_syncookies net.ipv4.conf.all.accept_redirects "
     "net.ipv4.conf.all.send_redirects net.ipv4.conf.all.accept_source_route net.ipv4.conf.all.log_martians "
     "kernel.randomize_va_space kernel.kptr_restrict kernel.dmesg_restrict kernel.unprivileged_bpf_disabled "
     "fs.protected_symlinks fs.protected_hardlinks fs.suid_dumpable 2>&1", False),
    # Cortafuegos
    ("cortafuegos", "nftables", "nft list ruleset 2>&1 | head -200", True),
    ("cortafuegos", "iptables (IPv4)", "iptables -S 2>&1 | head -150", True),
    ("cortafuegos", "iptables (IPv6)", "ip6tables -S 2>&1 | head -100", True),
    ("cortafuegos", "UFW", "command -v ufw >/dev/null && ufw status verbose 2>&1 || echo 'UFW no está instalado'", True),
    ("cortafuegos", "fail2ban", "command -v fail2ban-client >/dev/null && fail2ban-client status 2>&1 || echo 'fail2ban no está instalado'", True),
    # SSH
    ("ssh", "Configuración efectiva de SSH", "sshd -T 2>&1", True),
    ("ssh", "Ficheros de configuración de SSH",
     "grep -Ev '^\\s*(#|$)' /etc/ssh/sshd_config 2>&1; for f in /etc/ssh/sshd_config.d/*.conf; do [ -f \"$f\" ] && echo \"== $f\" && grep -Ev '^\\s*(#|$)' \"$f\"; done", False),
    ("ssh", "Claves autorizadas (huellas)",
     "for f in /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys; do [ -f \"$f\" ] && echo \"== $f\" && ssh-keygen -lf \"$f\"; done 2>&1", True),
    # Usuarios
    ("usuarios", "Cuentas con shell o UID 0", "getent passwd | awk -F: '$3==0 || $7 !~ /(nologin|false)$/'", False),
    ("usuarios", "Grupos con privilegios", "getent group sudo adm docker wheel lxd 2>&1", False),
    ("usuarios", "Reglas de sudo", "grep -Ehv '^\\s*(#|$)' /etc/sudoers /etc/sudoers.d/* 2>&1", True),
    ("usuarios", "Estado de las contraseñas", "passwd -S -a 2>&1 | head -60", True),
    ("usuarios", "Política de contraseñas y bloqueo",
     "grep -E '^(PASS_MAX_DAYS|PASS_MIN_DAYS|PASS_WARN_AGE|UMASK|ENCRYPT_METHOD)' /etc/login.defs 2>&1; "
     "grep -Ev '^\\s*(#|$)' /etc/pam.d/common-auth 2>&1", False),
    ("usuarios", "Últimos accesos", "last -n 25 -F 2>&1", False),
    ("usuarios", "Accesos fallidos", "lastb -n 25 -F 2>&1", True),
    # Registros
    ("registros", "SSH en los últimos 7 días",
     "journalctl -u ssh -u sshd --since '-7 days' --no-pager 2>/dev/null | grep -Ei 'accepted|failed|invalid|disconnect' | tail -120", True),
    ("registros", "Resumen de intentos fallidos por IP",
     "journalctl -u ssh -u sshd --since '-7 days' --no-pager 2>/dev/null | grep -Eio 'from [0-9a-f.:]+' | sort | uniq -c | sort -rn | head -25", True),
    ("registros", "Avisos y errores del sistema (2 días)", "journalctl -p warning --since '-2 days' --no-pager 2>/dev/null | tail -120", True),
    # Servicios
    ("servicios", "Servicios en ejecución", "systemctl list-units --type=service --state=running --no-pager --no-legend", False),
    ("servicios", "Servicios habilitados al arrancar", "systemctl list-unit-files --state=enabled --no-pager --no-legend", False),
    ("servicios", "Tareas programadas",
     "systemctl list-timers --no-pager 2>&1 | head -40; cat /etc/crontab 2>&1; ls -la /etc/cron.d 2>&1; crontab -l 2>&1", False),
    ("servicios", "Servidores web y proxys",
     "ls /etc/nginx/sites-enabled /etc/caddy /etc/apache2/sites-enabled 2>&1; "
     "command -v nginx >/dev/null && nginx -T 2>&1 | grep -Ev '^\\s*(#|$)' | head -150; "
     "[ -f /etc/caddy/Caddyfile ] && grep -Ev '^\\s*(#|$)' /etc/caddy/Caddyfile | head -80", True),
    ("servicios", "Dónde viven las aplicaciones", "ls -la /opt /srv 2>&1 | head -60", False),
    ("servicios", "Procesos con más recursos", "ps -eo user,pid,%cpu,%mem,comm --sort=-%cpu | head -25", False),
    # Docker
    ("docker", "Versión de Docker", "command -v docker >/dev/null && docker version --format 'cliente {{.Client.Version}} servidor {{.Server.Version}}' 2>&1 || echo 'Docker no está instalado'", True),
    ("docker", "Contenedores", "docker ps -a --format 'table {{.Names}}\\t{{.Image}}\\t{{.Status}}\\t{{.Ports}}' 2>&1", True),
    ("docker", "Configuración de seguridad de cada contenedor",
     "for c in $(docker ps -q 2>/dev/null); do docker inspect --format "
     "'{{.Name}} imagen={{.Config.Image}} usuario={{.Config.User}} privilegiado={{.HostConfig.Privileged}} "
     "capacidades_añadidas={{.HostConfig.CapAdd}} red={{.HostConfig.NetworkMode}} pid={{.HostConfig.PidMode}} "
     "solo_lectura={{.HostConfig.ReadonlyRootfs}} reinicio={{.HostConfig.RestartPolicy.Name}} "
     "puertos={{json .HostConfig.PortBindings}} montajes={{range .Mounts}}[{{.Source}} -> {{.Destination}} rw={{.RW}}] {{end}}' \"$c\"; done 2>&1", True),
    ("docker", "Avisos recientes en los registros de los contenedores",
     "for c in $(docker ps --format '{{.Names}}' 2>/dev/null); do echo \"== $c\"; docker logs --since 72h --tail 300 \"$c\" 2>&1 "
     "| grep -Ei 'warn|error|fail|denied|notice|deprecat|unauthori|invalid' | tail -15; done", True),
    ("docker", "Redes de Docker", "docker network ls 2>&1", True),
    ("docker", "Imágenes", "docker images --format '{{.Repository}}:{{.Tag}} {{.CreatedSince}} {{.Size}}' 2>&1 | head -40", True),
    ("docker", "Socket y configuración del demonio", "ls -l /var/run/docker.sock 2>&1; cat /etc/docker/daemon.json 2>&1", True),
    ("docker", "Ficheros docker compose",
     "for f in $(find / -xdev -maxdepth 5 \\( -name 'docker-compose*.y*ml' -o -name 'compose.y*ml' \\) 2>/dev/null | head -10); do echo \"== $f\"; cat \"$f\"; done", True),
    # Ficheros y endurecimiento
    ("ficheros", "Permisos de ficheros sensibles",
     "stat -c '%a %U:%G %n' /etc/passwd /etc/shadow /etc/gshadow /etc/group /etc/sudoers /etc/ssh/sshd_config /root 2>&1", False),
    ("ficheros", "Programas SUID/SGID", "find / -xdev -type f \\( -perm -4000 -o -perm -2000 \\) 2>/dev/null | head -80", True),
    ("ficheros", "Directorios escribibles por todos sin sticky bit", "find / -xdev -type d -perm -0002 ! -perm -1000 2>/dev/null | head -40", True),
    ("ficheros", "Opciones de montaje", "findmnt -no TARGET,FSTYPE,OPTIONS / /tmp /var /home /dev/shm 2>&1", False),
    ("ficheros", "AppArmor", "command -v aa-status >/dev/null && aa-status 2>&1 | head -25 || echo 'AppArmor no está disponible'", True),
    ("ficheros", "Ficheros de secretos legibles por cualquier usuario",
     "find /home /opt /srv /root /etc -xdev -maxdepth 5 -type f \\( -name '.env' -o -name '*.env' -o -name '*.key' -o -name '*.pem' "
     "-o -name '*.p12' -o -name 'id_*' ! -name '*.pub' \\) -perm -o+r 2>/dev/null | head -40; echo '(fin de la lista)'", True),
    ("ficheros", "Copias automáticas del sistema en /var/backups (no son copias de los datos)", "ls -la /var/backups 2>&1 | head -20", False),
    # Auditoría automática
    ("lynis", "Avisos y sugerencias de Lynis",
     "if command -v lynis >/dev/null; then lynis audit system --quick --no-colors >/dev/null 2>&1; "
     "grep -E '^(warning|suggestion)\\[\\]=' /var/log/lynis-report.dat 2>&1 | head -120; "
     "grep -E '^hardening_index=' /var/log/lynis-report.dat 2>&1; else echo 'Lynis no está instalado'; fi", True),
]

AREAS = {
    "sistema": "Sistema", "actualizaciones": "Actualizaciones", "red": "Red", "cortafuegos": "Cortafuegos",
    "ssh": "SSH", "usuarios": "Usuarios y accesos", "registros": "Registros", "servicios": "Servicios",
    "docker": "Docker", "ficheros": "Ficheros y endurecimiento", "lynis": "Lynis", "investigacion": "Investigación",
}

# ---------------------------------------------------------------------------- validación
# Programas que las IA pueden pedir en las rondas de investigación. Todos leen; ninguno modifica.
PERMITIDOS = {
    "cat", "head", "tail", "ls", "stat", "file", "wc", "sort", "uniq", "cut", "tr", "grep", "egrep", "zgrep", "zcat",
    "find", "readlink", "realpath", "md5sum", "sha256sum", "id", "groups", "getent", "who", "w", "last", "lastb",
    "lastlog", "uptime", "uname", "hostname", "hostnamectl", "timedatectl", "df", "du", "free", "ps", "pgrep", "ss",
    "netstat", "lsof", "lsblk", "findmnt", "ip", "systemctl", "journalctl", "docker", "dpkg", "dpkg-query", "apt",
    "apt-cache", "apt-get", "sysctl", "iptables", "ip6tables", "nft", "ufw", "fail2ban-client", "sshd", "ssh-keygen",
    "openssl", "crontab", "aa-status", "getenforce", "tailscale", "lynis", "needrestart", "debsecan", "chage", "passwd",
    "faillock", "lsmod", "modinfo", "dmesg", "printenv", "date", "nproc", "lscpu", "mount",
    "diff", "cmp", "basename", "dirname", "sudo",
    # más utilidades de solo lectura para que las IA inspeccionen con libertad
    "getfacl", "lsattr", "sestatus", "ausearch", "strings", "which", "arp",
    "iptables-save", "ip6tables-save", "vmstat", "iostat",
    # comprobación activa NO destructiva, siempre contra el propio servidor (nada de atacar ni cambiar estado)
    "curl", "wget", "nc", "ncat", "dig", "host", "nslookup", "getcap", "ldd",
}
# Programas de comprobación activa: conectan y leen (banner, respuesta HTTP, TLS), pero no atacan ni modifican.
ACTIVOS = {"curl", "wget", "nc", "ncat"}
_LOCAL = re.compile(r"^(https?://)?(127\.0\.0\.1|localhost|\[::1\]|::1)(:\d+)?([/?].*)?$", re.I)


def _destino_local(arg: str) -> bool:
    """True si el destino es el propio servidor (bucle local). Evita que se use para sondear otras máquinas."""
    return bool(_LOCAL.match(arg))
SUBCOMANDOS = {
    "systemctl": {"status", "show", "list-units", "list-unit-files", "list-timers", "list-sockets", "is-enabled",
                  "is-active", "is-failed", "cat", "list-dependencies"},
    "docker": {"ps", "inspect", "images", "version", "info", "network", "volume", "logs", "port", "top", "stats", "image",
               "container", "compose", "system", "history"},
    "apt": {"list", "show", "policy"},
    "apt-cache": {"policy", "show", "madison", "depends", "rdepends", "search"},
    "nft": {"list"},
    "ufw": {"status"},
    "fail2ban-client": {"status", "get", "banned"},
    "tailscale": {"status", "netcheck", "version", "ip", "whois"},
    "lynis": {"show", "audit"},
    "openssl": {"x509", "version", "s_client", "ciphers"},
    "timedatectl": {"status", "show", "show-timesync", "timesync-status"},
    "hostnamectl": {"status"},
    "ip": {"addr", "address", "a", "route", "r", "link", "l", "rule", "neigh", "n", "-br", "-brief", "-s", "-d", "-4", "-6", "-j"},
}
DOCKER_SUB2_PROHIBIDOS = {"rm", "prune", "create", "connect", "disconnect", "kill", "stop", "start", "restart",
                          "exec", "run", "up", "down", "pull", "push", "build", "rmi", "tag", "update", "pause",
                          "unpause", "rename", "cp", "commit", "import", "load", "save", "export", "attach"}
FIND_PROHIBIDOS = {"-exec", "-execdir", "-delete", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"}
SECRETOS = re.compile(
    r"(/etc/g?shadow|id_(rsa|ed25519|ecdsa|dsa)(?!\.pub)|\.env\b|privkey|private|\.key\b|rsa_key|db\.sqlite3|\.kdbx|"
    r"_history|/proc/[^ ]*/environ|secrets?\b|\.pem\b|\.p12\b|\.pfx\b|password|passwd-|credentials|token)",
    re.I,
)


def validar_comando(comando: str) -> tuple[bool, str]:
    """Decide si un comando pedido por una IA se puede ejecutar sin riesgo. Devuelve (vale, motivo)."""
    c = (comando or "").strip()
    if not c:
        return False, "comando vacío"
    if len(c) > 400:
        return False, "demasiado largo"
    limpio = c.replace("2>/dev/null", "").replace("2>&1", "")
    for patron, motivo in ((r"[;&`]", "no se permite encadenar órdenes"), (r"\$\(|\$\{|\$[A-Za-z_]", "no se permiten sustituciones"),
                           (r"[<>]", "no se permiten redirecciones"), (r"\|\|", "no se permite encadenar órdenes"),
                           (r"[\n\r]", "una sola línea")):
        if re.search(patron, limpio):
            return False, motivo
    try:
        tramos = [shlex.split(t) for t in limpio.split("|")]
    except ValueError:
        return False, "comillas sin cerrar"
    for palabras in tramos:
        if not palabras:
            return False, "tubería vacía"
        if palabras[0] == "sudo":
            if palabras[1:2] != ["-n"]:
                return False, "sudo solo con -n"
            palabras = palabras[2:]
            if not palabras:
                return False, "sudo sin comando"
        prog = Path(palabras[0]).name
        args = palabras[1:]
        if prog not in PERMITIDOS or prog == "sudo":
            return False, f"«{prog}» no está en la lista de programas de solo lectura"
        for a in args:
            if prog in ("grep", "egrep", "zgrep") and "/" not in a:
                continue  # el patrón de búsqueda puede nombrar «password» sin leer ningún secreto
            if SECRETOS.search(a):
                return False, f"puede leer secretos ({a})"
        if prog in SUBCOMANDOS:
            sub = next((a for a in args if not a.startswith("-")), None) if prog != "ip" else (args[0] if args else None)
            if prog == "ip":
                if any(a in {"add", "del", "delete", "set", "flush", "change", "replace", "append"} for a in args):
                    return False, "ip solo para consultar"
            elif sub not in SUBCOMANDOS[prog]:
                return False, f"«{prog} {sub or ''}» no es una consulta permitida"
            if prog == "docker" and any(a in DOCKER_SUB2_PROHIBIDOS for a in args):
                return False, "docker solo para consultar"
            if prog == "docker" and sub == "compose" and not any(a in ("ls", "ps", "config", "images") for a in args):
                return False, "docker compose solo ls, ps, config o images"
            if prog == "lynis" and sub == "audit" and args[:2] != ["audit", "system"]:
                return False, "lynis solo audit system"
        if prog == "find" and any(a in FIND_PROHIBIDOS for a in args):
            return False, "find sin acciones"
        if prog == "journalctl" and any(a.startswith(("--vacuum", "--rotate", "--flush", "--sync", "--relinquish")) for a in args):
            return False, "journalctl solo para leer"
        if prog == "apt-get" and not any(a in ("-s", "--simulate", "--dry-run", "--just-print") for a in args):
            return False, "apt-get solo en simulación (-s)"
        if prog == "dpkg" and not any(a in ("-l", "-s", "-L", "-S", "-V", "--verify", "--list", "--status", "--listfiles", "--search", "--audit", "-C") for a in args):
            return False, "dpkg solo para consultar"
        if prog == "sysctl" and (any(a in ("-w", "--write", "-p", "--load", "--system") for a in args) or any("=" in a for a in args)):
            return False, "sysctl solo para leer"
        if prog in ("iptables", "ip6tables") and not set(a for a in args if a.startswith("-")) <= {"-S", "-L", "-n", "-v", "-t", "--list", "--line-numbers", "-x", "--list-rules"}:
            return False, "iptables solo para listar"
        if prog == "crontab" and args != ["-l"] and not (len(args) == 3 and args[0] == "-l" and args[1] == "-u") and not (len(args) == 3 and args[0] == "-u" and args[2] == "-l"):
            return False, "crontab solo -l"
        if prog == "ssh-keygen" and not any(a in ("-l", "-lf") for a in args):
            return False, "ssh-keygen solo para huellas (-l)"
        if prog == "sshd" and args not in (["-T"], ["-t"]) and not (args and args[0] == "-T"):
            return False, "sshd solo -T"
        if prog == "passwd" and not any(a in ("-S", "--status") for a in args):
            return False, "passwd solo -S"
        if prog == "chage" and "-l" not in args:
            return False, "chage solo -l"
        if prog == "faillock" and any(a == "--reset" for a in args):
            return False, "faillock sin --reset"
        if prog == "needrestart" and not set(args) <= {"-b", "-r", "l"}:
            return False, "needrestart solo -b"
        if prog == "mount" and args:
            return False, "mount solo para listar"
        if prog == "dmesg" and any(a in ("-C", "-c", "--clear", "--read-clear", "-n", "--console-level", "-D", "-E") for a in args):
            return False, "dmesg solo para leer"
        if prog == "hostname" and args and not all(a.startswith("-") for a in args):
            return False, "hostname solo para consultar"
        if prog == "date" and any(a.startswith(("-s", "--set")) for a in args):
            return False, "date solo para consultar"
        if prog == "openssl" and args and args[0] == "s_client" and not any(a.startswith("127.") or a.startswith("localhost") for a in args):
            return False, "openssl s_client solo contra el propio servidor"
        if prog in ("curl", "wget"):
            urls = [a for a in args if not a.startswith("-")]
            if not urls or not all(_destino_local(u) for u in urls):
                return False, "curl/wget solo contra el propio servidor (127.0.0.1 o localhost)"
            prohibidos = {"-o", "-O", "--output", "--output-dir", "-T", "--upload-file", "-d", "--data", "--data-binary",
                          "--data-raw", "--data-urlencode", "-F", "--form", "-L", "--location", "-e", "--referer",
                          "-K", "--config", "--remote-name", "-i"}
            if any(a in prohibidos for a in args):
                return False, "curl/wget solo para leer la respuesta (sin enviar datos, subir, seguir redirecciones ni guardar)"
            metodos = [args[i + 1] for i, a in enumerate(args) if a in ("-X", "--request") and i + 1 < len(args)]
            if any(m.upper() not in ("GET", "HEAD") for m in metodos):
                return False, "curl solo GET o HEAD"
        if prog in ("nc", "ncat"):
            if any(a in ("-e", "-c", "--exec", "--sh-exec", "--lua-exec", "-l", "--listen", "-k", "--keep-open") for a in args):
                return False, "nc solo para conectar y leer el banner (sin escuchar ni ejecutar nada)"
            destinos = [a for a in args if not a.startswith("-")]
            if not destinos or not _destino_local(destinos[0]):
                return False, "nc solo contra el propio servidor"
    return True, "ok"


# ---------------------------------------------------------------------------- validación de ARREGLOS
# Programas que SÍ pueden modificar el servidor, solo dentro de un arreglo aprobado por la persona.
ARREGLO_PROG = {
    "sed", "systemctl", "ufw", "nft", "iptables", "ip6tables", "chmod", "chown", "apt-get", "apt",
    "docker", "usermod", "gpasswd", "deluser", "passwd", "chage", "rm", "sysctl", "fail2ban-client",
    "unattended-upgrade", "mkdir",
}
# Unidades de SSH: nunca se paran, deshabilitan ni enmascaran desde un arreglo (dejaría sin acceso).
_SSH_UNIDADES = {"ssh", "sshd", "ssh.service", "sshd.service", "ssh.socket"}
# Operaciones destructivas: prohibidas en un arreglo aunque la persona lo apruebe.
_ARREGLO_PELIGRO = (
    "rm -r", "rm -rf", "rm -fr", "mkfs", "shred", "fdisk", "parted", "shutdown", "reboot", "halt",
    "poweroff", "init 0", "init 6", "userdel", "--remove-home", "chmod 777", "chmod -r 777", "777",
    "nft flush", "iptables -f", "ip6tables -f", "ufw disable", "ufw reset", "ufw --force reset",
    "flush ruleset", "docker system prune", "prune",
)


def validar_arreglo(comando: str) -> tuple[bool, str]:
    """Decide si un comando que MODIFICA el servidor se puede aplicar. Mucho más estricto que la lectura."""
    c = (comando or "").strip()
    if not c:
        return False, "comando vacío"
    if len(c) > 500:
        return False, "demasiado largo"
    limpio = c.replace("2>/dev/null", "").replace("2>&1", "")
    for patron, motivo in ((r"[;&`]", "un arreglo es una sola orden, sin encadenar"),
                           (r"\$\(|\$\{|\$[A-Za-z_]", "sin sustituciones"), (r"[<>]", "sin redirecciones"),
                           (r"\|", "sin tuberías"), (r"[\n\r]", "una sola línea"), (r"\*", "sin comodines")):
        if re.search(patron, limpio):
            return False, motivo
    try:
        palabras = shlex.split(limpio)
    except ValueError:
        return False, "comillas sin cerrar"
    if palabras and palabras[0] == "sudo":
        if palabras[1:2] != ["-n"]:
            return False, "sudo solo con -n"
        palabras = palabras[2:]
    if not palabras:
        return False, "sin comando"
    low = " ".join(palabras).lower()
    if any(p in low for p in _ARREGLO_PELIGRO):
        return False, "operación destructiva: no se aplica automáticamente"
    prog = Path(palabras[0]).name
    args = palabras[1:]
    if prog not in ARREGLO_PROG or prog == "sudo":
        return False, f"«{prog}» no está permitido en un arreglo automático"
    sub = next((a for a in args if not a.startswith("-")), None)

    if prog == "sed":
        if not any(a == "-i" or a.startswith("-i") for a in args):
            return False, "sed solo edita en el sitio (-i), con copia previa"
        noflag = [a for a in args if not a.startswith("-")]
        if len(noflag) < 2 or not noflag[-1].startswith("/"):
            return False, "sed necesita el script y la ruta del fichero"
        seg_ok = re.compile(r"^\s*(?:[0-9]+|\$|/(?:\\.|[^/])*/)?\s*(?:s(.)(?:\\.|(?!\1).)*\1(?:\\.|(?!\1).)*\1[gipI0-9]*|d)\s*$")
        for sc in noflag[:-1]:
            for seg in sc.split(";"):
                if seg.strip() and not seg_ok.match(seg):
                    return False, "sed solo sustituciones s/// o borrado d (sin ejecutar ni escribir ficheros)"
    elif prog == "systemctl":
        verbo = sub
        if verbo in ("stop", "disable", "mask", "kill") and any(u in _SSH_UNIDADES or u.startswith(("ssh", "sshd")) for u in args):
            return False, "no se puede parar ni deshabilitar SSH desde un arreglo"
        if verbo not in ("reload", "restart", "try-restart", "try-reload-or-restart", "reload-or-restart",
                         "start", "stop", "enable", "disable", "mask", "unmask", "daemon-reload"):
            return False, f"systemctl «{verbo}» no está permitido en un arreglo"
    elif prog == "ufw":
        if sub not in ("allow", "deny", "reject", "limit", "delete", "default", "reload", "route"):
            return False, "ufw: solo reglas (allow/deny/limit/delete/default/reload)"
    elif prog in ("nft", "iptables", "ip6tables"):
        pass  # añadir reglas; flush/-F ya están en la lista de peligro. Se marca como acceso crítico.
    elif prog in ("apt-get", "apt"):
        if sub not in ("update", "upgrade", "dist-upgrade", "full-upgrade", "install"):
            return False, "apt solo update/upgrade/install (no remove ni purge)"
        if sub in ("upgrade", "dist-upgrade", "full-upgrade", "install") and not any(a in ("-y", "--yes", "--assume-yes") for a in args):
            return False, "apt debe ser no interactivo (-y)"
    elif prog == "docker":
        if sub not in ("restart", "start", "stop", "update", "compose"):
            return False, "docker solo restart/start/stop/update/compose"
        if sub == "compose" and not any(a in ("up", "restart", "start", "stop") for a in args):
            return False, "docker compose solo up/restart/start/stop"
        if sub == "compose" and "down" in args:
            return False, "docker compose down no está permitido"
    elif prog == "usermod":
        if not (set(args) & {"-L", "--lock"}) and not any(a in ("-s", "--shell") for a in args):
            return False, "usermod solo para bloquear (-L) o poner shell nologin (-s)"
        if any(a in ("-G", "--groups", "-aG", "-a", "-p", "--password", "-u", "--uid") for a in args):
            return False, "usermod no cambia grupos ni contraseñas en un arreglo"
    elif prog == "gpasswd":
        if "-d" not in args:
            return False, "gpasswd solo para sacar a alguien de un grupo (-d)"
    elif prog == "deluser":
        noflag = [a for a in args if not a.startswith("-")]
        if len(noflag) != 2:
            return False, "deluser solo para sacar a un usuario de un grupo (usuario grupo)"
    elif prog == "passwd":
        if not (set(args) & {"-l", "--lock"}):
            return False, "passwd solo para bloquear una cuenta (-l)"
    elif prog == "rm":
        noflag = [a for a in args if not a.startswith("-")]
        if len(noflag) != 1 or not noflag[0].startswith("/") or noflag[0].rstrip("/") == "" or noflag[0].count("/") < 2:
            return False, "rm solo un fichero concreto por su ruta"
        if any(a not in ("-f", "--force") for a in args if a.startswith("-")):
            return False, "rm solo con -f"
    elif prog == "sysctl":
        if not any(a in ("-w", "--write") for a in args) or not any("=" in a for a in args):
            return False, "sysctl solo -w clave=valor"
    elif prog == "chmod":
        modo = sub or ""
        if re.search(r"[0-7]?[0-7][0-7][2367]$", modo) or "o+w" in modo or "o=w" in modo or "+w" in modo and "o" in modo:
            return False, "ese chmod deja el fichero escribible por todos"
        if any(a in ("-R", "--recursive") for a in args):
            return False, "chmod sin -R en un arreglo"
    return True, "ok"


# ---------------------------------------------------------------------------- redacción
_REDACCIONES = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[CLAVE PRIVADA OCULTA]"),
    (re.compile(r"(?im)^(\s*(?:-\s*)?[\"']?[-\w.]*(?:pass(?:word|wd|phrase)?|secret|token|api[_-]?key|private[_-]?key|"
                r"access[_-]?key|credential)[-\w.]*[\"']?\s*[:=]\s*)(\S.*)$"), r"\1[OCULTO]"),
    (re.compile(r"(?i)\b([\w.-]*(?:token|secret|password|passwd|api[_-]?key)[\w.-]*=)([^\s'\"]+)"), r"\1[OCULTO]"),
    (re.compile(r"(?i)(bearer\s+)[a-z0-9._\-]{12,}"), r"\1[OCULTO]"),
    (re.compile(r"\$(?:argon2\w*|2[aby]|6|5|y)\$[^\s'\"]{10,}"), "[HASH OCULTO]"),
    (re.compile(r"\b(?:sk|pk|ghp|gho|xox[abp])[-_][A-Za-z0-9_\-]{16,}"), "[CLAVE OCULTA]"),
]


def redactar(texto: str) -> str:
    """Oculta contraseñas, tokens, hashes y claves privadas antes de que la salida llegue a ningún modelo."""
    for patron, sustituto in _REDACCIONES:
        texto = patron.sub(sustituto, texto)
    return texto


# ---------------------------------------------------------------------------- ejecución
def _script(comandos: list[dict], usar_sudo: bool) -> str:
    lineas = ["export LC_ALL=C LANG=C", "S=''"]
    if usar_sudo:
        lineas.append("if sudo -n true 2>/dev/null; then S='sudo -n'; fi")
    for c in comandos:
        cmd = ("$S " if c.get("root") else "") + "bash -c " + shlex.quote(c["comando"])
        lineas.append(f"echo '@@SARA_INICIO {c['id']}@@'")
        lineas.append(f"timeout {TIMEOUT_COMANDO} {cmd} 2>&1 | head -c {MAX_SALIDA + 200}")
        lineas.append(f"echo \"@@SARA_FIN {c['id']} ${{PIPESTATUS[0]}}@@\"")
    return "\n".join(lineas) + "\n"


def _orden(servidor: dict) -> list[str]:
    if servidor.get("host") == "local":
        return ["bash", "-s"]
    orden = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new",
             "-o", "ServerAliveInterval=30", "-p", str(int(servidor.get("puerto") or 22))]
    if servidor.get("clave"):
        orden += ["-i", str(Path(servidor["clave"]).expanduser())]
    destino = f"{servidor['usuario']}@{servidor['host']}" if servidor.get("usuario") else servidor["host"]
    return orden + [destino, "bash -s"]


def ejecutar_lote(servidor: dict, comandos: list[dict]) -> list[dict]:
    """Ejecuta varios comandos en una sola sesión y devuelve [{id, codigo, salida}]."""
    if not comandos:
        return []
    try:
        proc = subprocess.run(_orden(servidor), input=_script(comandos, bool(servidor.get("sudo"))).encode(),
                              capture_output=True, timeout=TIMEOUT_SESION)
    except FileNotFoundError:
        raise ErrorConexion("No se encuentra el programa ssh en este equipo. En Windows viene con «Cliente OpenSSH» "
                            "(Configuración > Aplicaciones > Características opcionales).")
    except subprocess.TimeoutExpired:
        raise ErrorConexion(f"La sesión SSH superó {TIMEOUT_SESION} s.")
    salida = proc.stdout.decode("utf-8", errors="replace")
    if "@@SARA_INICIO" not in salida:
        error = proc.stderr.decode("utf-8", errors="replace").strip() or f"código {proc.returncode}"
        raise ErrorConexion(f"No se pudo conectar con {servidor.get('host')}: {error[-500:]}")
    resultados = []
    for c in comandos:
        m = re.search(rf"@@SARA_INICIO {re.escape(c['id'])}@@\n(.*?)@@SARA_FIN {re.escape(c['id'])} (\d+)@@", salida, re.S)
        if not m:
            resultados.append({"id": c["id"], "codigo": None, "salida": "(sin resultado: la sesión se cortó antes)"})
            continue
        texto = m.group(1)
        if len(texto) > MAX_SALIDA:
            texto = texto[:MAX_SALIDA] + "\n[… salida recortada …]"
        resultados.append({"id": c["id"], "codigo": int(m.group(2)), "salida": redactar(texto.rstrip())})
    return resultados


class ErrorConexion(Exception):
    pass


# ---------------------------------------------------------------------------- almacén de servidores
class Servidores:
    """Lista de servidores que el responsable autoriza a auditar (data/servidores.json)."""

    def __init__(self, ruta: Path):
        self.ruta = Path(ruta)
        self._cerrojo = threading.Lock()

    def _leer(self) -> list[dict]:
        if not self.ruta.exists():
            return []
        try:
            return json.loads(self.ruta.read_text(encoding="utf-8")).get("servidores", [])
        except (OSError, ValueError):
            return []

    def _escribir(self, lista: list[dict]) -> None:
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        self.ruta.write_text(json.dumps({"servidores": lista}, ensure_ascii=False, indent=2), encoding="utf-8")

    def listar(self) -> list[dict]:
        return self._leer()

    def obtener(self, sid: str) -> dict | None:
        return next((s for s in self._leer() if s["id"] == sid), None)

    def guardar(self, datos: dict) -> dict:
        nombre = str(datos.get("nombre") or "").strip()
        host = str(datos.get("host") or "").strip()
        if not nombre or not host:
            raise ValueError("Hacen falta un nombre y una dirección (host)")
        if not re.fullmatch(r"[A-Za-z0-9._:\-\[\]]+", host):
            raise ValueError("La dirección solo puede tener letras, números, puntos, guiones y dos puntos")
        usuario = str(datos.get("usuario") or "").strip()
        if usuario and not re.fullmatch(r"[a-z_][a-z0-9_.\-]*", usuario):
            raise ValueError("Nombre de usuario no válido")
        puerto = int(datos.get("puerto") or 22)
        if not 1 <= puerto <= 65535:
            raise ValueError("Puerto no válido")
        with self._cerrojo:
            lista = self._leer()
            sid = datos.get("id") or nuevo_id("srv")
            previo = next((s for s in lista if s["id"] == sid), None)
            nuevo = {
                "id": sid, "nombre": nombre, "host": host, "usuario": usuario, "puerto": puerto,
                "clave": str(datos.get("clave") or "").strip(), "sudo": bool(datos.get("sudo")),
                "descripcion": str(datos.get("descripcion") or "").strip()[:500],
                "creado_en": (previo or {}).get("creado_en") or ahora_iso(),
                "autorizado": bool(datos.get("autorizado")),
            }
            if not nuevo["autorizado"]:
                raise ValueError("Confirma que el servidor es tuyo o que tienes autorización para auditarlo")
            lista = [s for s in lista if s["id"] != sid] + [nuevo]
            self._escribir(lista)
        return nuevo

    def eliminar(self, sid: str) -> bool:
        with self._cerrojo:
            lista = self._leer()
            nueva = [s for s in lista if s["id"] != sid]
            self._escribir(nueva)
            return len(nueva) != len(lista)


def probar_conexion(servidor: dict) -> dict:
    r = ejecutar_lote(servidor, [{"id": "p1", "comando": "id; uname -srm; (sudo -n true 2>/dev/null && echo 'sudo sin contraseña: sí') || echo 'sudo sin contraseña: no'", "root": False}])
    return {"ok": True, "salida": r[0]["salida"]}
