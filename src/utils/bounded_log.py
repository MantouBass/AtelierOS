"""Bounded UTF-8 stdout/stderr for the portable desktop entry point."""
import io
from pathlib import Path
import threading


class BoundedLogStream(io.TextIOBase):
    def __init__(self,path,max_bytes=5*1024*1024,backups=3,fallback=None):
        super().__init__()
        if max_bytes<4 or backups<1:raise ValueError('Invalid log limits')
        self.path=Path(path);self.max_bytes=max_bytes;self.backups=backups
        self.lock=threading.RLock();self.fallback=fallback;self.warned=False

    @property
    def encoding(self):return 'utf-8'

    def write(self,text):
        with self.lock:
            try:
                data=text.encode('utf-8',errors='replace')
                while data:
                    count=min(len(data),self.max_bytes)
                    while count<len(data) and data[count]&0xc0==0x80:count-=1
                    size=self.path.stat().st_size if self.path.exists() else 0
                    if size+count>self.max_bytes:
                        for index in range(self.backups,0,-1):
                            source=self.path if index==1 else Path(str(self.path)+'.'+str(index-1))
                            target=Path(str(self.path)+'.'+str(index))
                            if source.exists():source.replace(target)
                    with self.path.open('ab') as handle:handle.write(data[:count])
                    data=data[count:]
                self.warned=False
            except OSError:
                if not self.warned and self.fallback:
                    self.warned=True
                    try:self.fallback.write('Desktop log unavailable; application continues.\n')
                    except Exception:pass
        return len(text)

    def flush(self):pass
