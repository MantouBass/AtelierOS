const fs = require('node:fs');
function createBoundedWriter(file, maxBytes = 5 * 1024 * 1024, backups = 3, onError = () => {}) {
  if (!Number.isSafeInteger(maxBytes) || maxBytes < 4 || !Number.isSafeInteger(backups) || backups < 1) throw new RangeError('Invalid log limits');
  let warned=false;
  return chunk => {
    try {
    let buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk));
    while (buffer.length) {
      let count = Math.min(buffer.length, maxBytes);
      while (count < buffer.length && (buffer[count] & 0xc0) === 0x80) count--;
      const size = fs.existsSync(file) ? fs.statSync(file).size : 0;
      if (size + count > maxBytes) {
        for (let i = backups; i >= 1; i--) {
          const source = i === 1 ? file : `${file}.${i - 1}`, target = `${file}.${i}`;
          if (fs.existsSync(target)) fs.unlinkSync(target);
          if (fs.existsSync(source)) fs.renameSync(source, target);
        }
      }
      fs.appendFileSync(file, buffer.subarray(0, count));
      buffer = buffer.subarray(count);
    }
    warned=false;return true;
    } catch (error) {
      if(!warned){warned=true;try{onError(error);}catch{}}
      return false;
    }
  };
}
module.exports = {createBoundedWriter};
