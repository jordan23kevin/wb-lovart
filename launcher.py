import subprocess, sys

p = subprocess.Popen(
    [sys.executable, '-u', 'wb_lovart.py'],
    stdout=sys.stdout, stderr=sys.stderr,
    cwd=r'E:\Hermes\项目\WB-Lovart'
)
try:
    p.wait()
except KeyboardInterrupt:
    p.kill()
