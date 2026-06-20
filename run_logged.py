import subprocess, sys, os
log = open(r'E:\Hermes\项目\WB-Lovart\wb_output.log', 'w', buffering=1)
p = subprocess.Popen(
    [sys.executable, '-u', 'wb_lovart.py'],
    stdout=log, stderr=subprocess.STDOUT,
    cwd=r'E:\Hermes\项目\WB-Lovart'
)
try:
    p.wait()
except KeyboardInterrupt:
    p.kill()
