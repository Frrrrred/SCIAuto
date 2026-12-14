export const typstVersion="0.15.2";

export function desktopVenvName(name) {
  if (typeof name==="string" && /^venv(?:-[a-f0-9]{16})?$/.test(name)) return name;
}

export function macTypstCommand(name) {
  if (!desktopVenvName(name)) return;
  return '(py="$HOME/Library/Application Support/SCIAuto/'+name+'/bin/python" && '+
    '"$py" -IB -m ensurepip && "$py" -IB -m pip --isolated --require-virtualenv install '+
    '--index-url https://pypi.org/simple --only-binary=:all: --no-deps typst=='+typstVersion+')';
}
