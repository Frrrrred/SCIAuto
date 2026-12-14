import assert from "node:assert/strict";
import test from "node:test";
import {loadShell} from "./tests/shell_dom.mjs";

const [split] = await loadShell("components/split-workbench.js");

test("PDF labels distinguish partial previews, complete previews and unknown totals", () => {
  const preview = {ok:true, pages:["page1","page2"]};
  assert.match(split.pdfPreview(preview).label, /预览 2 页.*总页数未知/);
  assert.match(split.pdfPreview({...preview,pageCount:1}).label, /总页数未知/);
  assert.match(split.pdfPreview({...preview,pageCount:23}).label, /共 23 页.*预览 2 页/);
  assert.match(split.pdfPreview({...preview,pageCount:2}).label, /共 2 页$/);
  assert.deepEqual(split.pdfPreview(null).pageImages, []);
});
