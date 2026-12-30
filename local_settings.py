import base64
import ctypes as c
import json


class Blob(c.Structure):
    _fields_ = [("size", c.c_uint32), ("data", c.c_void_p)]


def protect(payload,address,decrypt=False):
    entropy = address.rstrip("/").encode()
    raw = c.create_string_buffer(payload)
    context = c.create_string_buffer(entropy)
    source = Blob(len(payload),c.addressof(raw))
    extra = Blob(len(entropy),c.addressof(context))
    output = Blob()
    api = c.WinDLL("crypt32",use_last_error=True)
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not fn(c.byref(source),None,c.byref(extra),None,None,1,c.byref(output)):
        raise c.WinError(c.get_last_error())
    try:
        return c.string_at(output.data,output.size)
    finally:
        c.windll.kernel32.LocalFree(c.c_void_p(output.data))


def save(path,config,limit,remember):
    address,model,key = config
    sealed = base64.b64encode(protect(key.encode(),address)).decode() if key and remember else ""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps([address,model,limit,sealed]),"utf8")
    tmp.replace(path)


def load(path,defaults):
    if not path.exists():
        return defaults,1,True
    address,model,limit,*saved = json.loads(path.read_text("utf8"))
    key = ""
    if saved and saved[0]:
        try:
            key = protect(base64.b64decode(saved[0]),address,True).decode()
        except (OSError,ValueError):
            pass
    return (address,model,key),limit,bool(key or not saved)
