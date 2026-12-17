"""Local Ollama sizing and observations. All measurements are optional."""
import ctypes
import os
from pathlib import Path
import shutil
import subprocess

from aieos import request


def machine_memory():
    values = {}
    if os.name == 'nt':
        # MEMORYSTATUSEX starts with two DWORDs followed by seven DWORDLONGs.
        memory = (ctypes.c_uint64 * 8)()
        memory[0] = ctypes.sizeof(memory)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
            values['ram_available_mib'] = memory[2] >> 20
            values['ram_used_mib'] = (memory[1] - memory[2]) >> 20
    return values


def resources(model):
    values = machine_memory()
    gpu = (Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32' / 'nvidia-smi.exe'
           if os.name == 'nt' else shutil.which('nvidia-smi'))
    if gpu:
        try:
            result = subprocess.run([gpu, '--query-gpu=memory.total,memory.free,utilization.gpu',
                                     '--format=csv,noheader,nounits'], timeout=2, check=True,
                                    capture_output=True, text=True,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            total, free, utilization = map(int, result.stdout.splitlines()[0].split(','))
            values.update(vram_total_mib=total, vram_free_mib=free, gpu_utilization_percent=utilization)
        except (ValueError, IndexError, OSError, subprocess.SubprocessError):
            pass
    try:
        for item in request('/api/ps', timeout=2)['models']:
            if item.get('name') != model:
                continue
            size, gpu_size = item.get('size'), item.get('size_vram')
            if type(size) is int and size > 0 and type(gpu_size) is int and gpu_size >= 0:
                values.update(model_vram_mib=gpu_size >> 20, offload_percent=round(100 * gpu_size / size, 1))
            if type(item.get('context_length')) is int:
                values['loaded_context'] = item['context_length']
    except (KeyError, OSError, TypeError, AttributeError, ValueError):
        pass
    return values


def window(model, fixed, input_bytes, memory):
    maximum = model.get('context')
    maximum = maximum if type(maximum) is int and maximum > 0 else 16384
    if fixed:
        return min(fixed, maximum)
    size = (model.get('size') or 0) >> 20
    available = memory.get('vram_free_mib', 0) + memory.get('model_vram_mib', 0)
    ram = memory.get('ram_available_mib', 0)
    target = 4096
    if size and ram >= 1536 and available >= size + 512 and input_bytes > 1900:
        target = 8192
        if ram >= 3072 and available >= size + 1536 and input_bytes > 5700:
            target = 16384
    return min(target, maximum)


def effort_for(model, selected):
    if selected:
        return selected
    supported = model.get('efforts') or []
    if 'off' in supported:
        return 'off'
    if 'low' in supported:
        return 'low'
    return None
