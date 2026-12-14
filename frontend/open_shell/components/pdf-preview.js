import { n as react } from "./sciauto-jsx-runtime.js";

const React = react();
const mime = "application/pdf";

// Close and supersede an entire chain, including hosts that ignore AbortSignal.
export function usePreviewJob(request) {
  const current = React.useRef(null);
  function cancel() {
    current.current?.abort();
    current.current = null;
  }
  React.useLayoutEffect(() => cancel, []);
  async function run(work, failed) {
    if (current.current) return;
    const controller = current.current = new AbortController();
    const {signal} = controller;
    const send = async (op, args) => {
      signal.throwIfAborted();
      const result = await request(op, args, signal);
      signal.throwIfAborted();
      return result;
    };
    try {
      await work(send, signal);
    } catch (error) {
      if (!signal.aborted) failed(error);
    } finally {
      if (current.current === controller) current.current = null;
    }
  }
  return {run, cancel};
}

export function hasPdfHeader(value) {
  return typeof value==="string"&&value.length>=12&&value.length%4===0&&
    /^[A-Za-z0-9+/]+={0,2}$/.test(value)&&atob(value.slice(0,12)).startsWith("%PDF-");
}

export function pdfBytes(encoded) {
  if (typeof encoded !== "string" || !encoded) throw Error("未收到 PDF 文件");
  const bytes = Uint8Array.fromBase64 ? Uint8Array.fromBase64(encoded) :
    Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
  return new Blob([bytes], {type:mime});
}

// Only a mounted consumer owns a URL. A late response can never allocate one.
export function PdfFrame({source, as = "iframe", ...props}) {
  const [url, setUrl] = React.useState("");
  React.useLayoutEffect(() => {
    if (typeof URL.createObjectURL !== "function") {
      if (typeof source === "string") setUrl("data:"+mime+";base64,"+source);
      return;
    }
    const blob = typeof source === "string" ? pdfBytes(source) : source;
    const link = URL.createObjectURL(blob);
    setUrl(link);
    return () => URL.revokeObjectURL(link);
  }, [source]);
  if (!url) return null;
  return React.createElement(as, {...props, [as==="object"?"data":"src"]:url, className:"sciauto-inline-pdf-frame"});
}
