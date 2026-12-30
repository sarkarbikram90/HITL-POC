"""
Execution Layer — runs approved commands on target hosts.

Supports:
  - AWS SSM Run Command (production)
  - Local subprocess execution (dev/testing)
  - Mock execution (demo/offline mode)

Set EXECUTOR=ssm | local | mock in .env
"""
import os
import shlex
import time
import logging
import subprocess
from datetime import datetime
from models import ExecutionResult
from validator import validate_command

logger = logging.getLogger(__name__)


# ── Mock execution ────────────────────────────────────────────────────────────

MOCK_OUTPUTS: dict[str, str] = {
    "df -h": (
        "Filesystem      Size  Used Avail Use% Mounted on\n"
        "/dev/xvda1       30G   28G  1.7G  95% /\n"
        "tmpfs           3.9G     0  3.9G   0% /dev/shm"
    ),
    "df": (
        "Filesystem      Size  Used Avail Use% Mounted on\n"
        "/dev/xvda1       30G   28G  1.7G  95% /"
    ),
    "du -sh /tmp/*": (
        "4.0K    /tmp/ansible-tmp\n"
        "1.2G    /tmp/app-cache\n"
        "340M    /tmp/pip-build"
    ),
    "find /tmp -type f -mtime +7 -delete": "Deleted 847 files (1.54 GB freed)",
    "find /var/log -type f -name '*.gz' -delete": "Deleted 23 compressed log files (340 MB freed)",
    "top -b -n 1 | head -20": (
        "top - 14:35:12 up 12 days,  3:22,  1 user,  load average: 4.82, 4.10, 3.88\n"
        "Tasks: 142 total,   3 running, 139 sleeping\n"
        "%Cpu(s): 97.2 us,  1.1 sy,  0.0 ni,  1.5 id,  0.0 wa\n"
        "PiB Mem :  15.6 total,   1.2 free,  12.1 used,   2.3 buff/cache\n\n"
        "  PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND\n"
        "12843 appuser   20   0 2450m  1.2g  21m S  87.2   7.7 142:33.12 python-worker\n"
        "  892 root      20   0  512m   55m  12m S   4.1   0.4   8:11.22 nginx"
    ),
    "ps aux --sort=-%cpu | head -10": (
        "USER       PID %CPU %MEM    VSZ   RSS TTY      STAT START   TIME COMMAND\n"
        "appuser  12843 87.2  7.7 2509248 1258432 ?    Sl   10:12 142:33 python-worker --queue=high\n"
        "root       892  4.1  0.4  524288  56320 ?     Ss   Jan14   8:11 nginx: master process"
    ),
    "uptime": "14:35:12 up 12 days,  3:22,  1 user,  load average: 4.82, 4.10, 3.88",
    "free -h": (
        "              total        used        free      shared  buff/cache   available\n"
        "Mem:            15G         12G        1.2G        234M        2.3G        2.8G\n"
        "Swap:          2.0G        1.8G        200M"
    ),
    "sync && echo 3 > /proc/sys/vm/drop_caches": "[OK] Page cache cleared. Freed approximately 2.1 GB.",
    "ip addr show": (
        "1: lo: <LOOPBACK,UP,LOWER_UP>\n"
        "    inet 127.0.0.1/8 scope host lo\n"
        "2: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP>\n"
        "    inet 10.0.1.45/24 brd 10.0.1.255 scope global eth0"
    ),
    "ip route show": (
        "default via 10.0.1.1 dev eth0 proto dhcp src 10.0.1.45 metric 100\n"
        "10.0.1.0/24 dev eth0 proto kernel scope link src 10.0.1.45"
    ),
    "ping -c 4 8.8.8.8": (
        "PING 8.8.8.8 (8.8.8.8) 56(84) bytes of data.\n"
        "64 bytes from 8.8.8.8: icmp_seq=1 ttl=116 time=1.23 ms\n"
        "64 bytes from 8.8.8.8: icmp_seq=2 ttl=116 time=1.18 ms\n"
        "--- 8.8.8.8 ping statistics ---\n"
        "4 packets transmitted, 4 received, 0% packet loss"
    ),
    "netstat -rn": (
        "Kernel IP routing table\n"
        "Destination     Gateway         Genmask         Flags   MSS Window  irtt Iface\n"
        "0.0.0.0         10.0.1.1        0.0.0.0         UG        0 0          0 eth0"
    ),
    "cat /etc/resolv.conf": "nameserver 10.0.0.2\nnameserver 8.8.8.8\nsearch ec2.internal",
    "lsof ": "No output (mock)",
}


def _mock_output(cmd: str) -> str:
    """Find a mock output for a command (prefix match)."""
    for key, output in MOCK_OUTPUTS.items():
        if cmd.strip().lower().startswith(key.lower().rstrip()):
            return output
    return f"[MOCK] Command executed successfully: {cmd}"


def _run_mock(commands: list[str], host: str) -> ExecutionResult:
    """Simulate execution with realistic mock outputs."""
    outputs = []
    for cmd in commands:
        time.sleep(0.1)  # simulate latency
        output = _mock_output(cmd)
        outputs.append(f"$ {cmd}\n{output}")
        logger.info("[MOCK EXEC] %s → %d chars output", cmd, len(output))

    return ExecutionResult(
        success=True,
        output="\n\n".join(outputs),
        executed_commands=commands,
        timestamp=datetime.utcnow().isoformat(),
    )


def _run_local(commands: list[str], host: str) -> ExecutionResult:
    """Run validated commands locally via subprocess without shell expansion."""
    outputs = []
    for cmd in commands:
        validation = validate_command(cmd)
        if not validation.is_allowed:
            outputs.append(f"$ {cmd}\n[BLOCKED: {validation.reason}]")
            logger.warning("[LOCAL EXEC] Blocked command: %s (%s)", cmd, validation.reason)
            continue
        try:
            argv = shlex.split(cmd)
            result = subprocess.run(
                argv, shell=False, capture_output=True, text=True, timeout=30
            )
            stdout = result.stdout or ""
            stderr = result.stderr or ""
            outputs.append(f"$ {cmd}\n{stdout}{stderr}".strip())
            logger.info("[LOCAL EXEC] %s (rc=%d)", cmd, result.returncode)
        except subprocess.TimeoutExpired:
            outputs.append(f"$ {cmd}\n[TIMEOUT after 30s]")
        except Exception as e:
            outputs.append(f"$ {cmd}\n[ERROR: {e}]")

    return ExecutionResult(
        success=True,
        output="\n\n".join(outputs),
        executed_commands=commands,
        timestamp=datetime.utcnow().isoformat(),
    )


def _run_ssm(commands: list[str], host: str) -> ExecutionResult:
    """Execute commands on a remote EC2 instance via AWS SSM Run Command."""
    try:
        import boto3

        ssm = boto3.client("ssm", region_name=os.getenv("AWS_REGION", "us-east-1"))

        # Resolve instance ID — host can be instance ID or Name tag
        instance_id = host
        if not host.startswith("i-"):
            ec2      = boto3.client("ec2", region_name=os.getenv("AWS_REGION", "us-east-1"))
            response = ec2.describe_instances(Filters=[
                {"Name": "tag:Name", "Values": [host]},
                {"Name": "instance-state-name", "Values": ["running"]},
            ])
            reservations = response.get("Reservations", [])
            if not reservations:
                raise ValueError(f"No running EC2 instance with Name tag '{host}'")
            instance_id = reservations[0]["Instances"][0]["InstanceId"]

        # SSM Run Command
        command_response = ssm.send_command(
            InstanceIds=[instance_id],
            DocumentName="AWS-RunShellScript",
            Parameters={"commands": commands},
            TimeoutSeconds=60,
            Comment=f"AI-L1-Remediation auto-remediation",
        )

        command_id = command_response["Command"]["CommandId"]
        logger.info("SSM command sent: %s on instance %s", command_id, instance_id)

        # Poll for completion (up to 90s)
        for attempt in range(18):
            time.sleep(5)
            invocation = ssm.get_command_invocation(
                CommandId=command_id, InstanceId=instance_id
            )
            status = invocation["Status"]
            logger.debug("SSM poll %d: status=%s", attempt + 1, status)
            if status in ("Success", "Failed", "Cancelled", "TimedOut"):
                break

        stdout = invocation.get("StandardOutputContent", "")
        stderr = invocation.get("StandardErrorContent", "")
        success = (status == "Success")

        return ExecutionResult(
            success=success,
            output=stdout,
            error=stderr if stderr else None,
            executed_commands=commands,
            timestamp=datetime.utcnow().isoformat(),
        )

    except Exception as e:
        logger.exception("SSM execution failed: %s", e)
        return ExecutionResult(
            success=False,
            output="",
            error=str(e),
            executed_commands=commands,
            timestamp=datetime.utcnow().isoformat(),
        )


# ── Public API ────────────────────────────────────────────────────────────────

def execute_commands(commands: list[str], host: str) -> ExecutionResult:
    """Run approved commands on target host using the configured executor."""
    executor = os.getenv("EXECUTOR", "mock").lower()
    logger.info("Executing %d commands on %s via %s", len(commands), host, executor)

    if executor == "ssm":
        return _run_ssm(commands, host)
    elif executor == "local":
        return _run_local(commands, host)
    else:
        return _run_mock(commands, host)
