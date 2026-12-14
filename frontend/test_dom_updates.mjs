import test from "node:test";
import assert from "node:assert/strict";
import {h, mount} from "./tests/shell_dom.mjs";

test("reusing media and vectors leaves identical live attributes alone", t => {
  const {root, box} = mount(t);
  const proto = Object.getPrototypeOf(box);
  proto.getAttribute = function(k) { return this.attrs[k] ?? null; };
  const writes = [];
  for (const method of ["setAttribute", "removeAttribute"]) {
    const original = proto[method];
    proto[method] = function(k, v) {
      writes.push([this.tagName,k]);
      return original.call(this,k,v);
    };
  }
  let clicked;
  const render = (count, src) => root.render(h("main",{},
    h("span",{},String(count)),
    h("img",{src,alt:"figure",onClick:()=>{clicked=count;}}),
    h("iframe",{src,hidden:false}),
    h("svg",{className:"figure"},h("path",{d:"M1 1",strokeWidth:2})),
    h("input",{value:"saved",disabled:true,"aria-pressed":false,style:{color:"red"}})));
  render(1, "a");
  const [,img,frame,svg,input] = box.firstChild.childNodes;
  assert.equal(input.attrs["aria-pressed"],"false");
  writes.length = 0;
  input.value = "external";
  render(2, "a");
  img.fire("click");
  assert.equal(clicked,2);
  assert.equal(input.value,"saved");
  assert.deepEqual(writes,[]);
  img.attrs.src = "external";
  delete svg.firstChild.attrs.d;
  render(3, "a");
  assert.deepEqual(writes,[["IMG","src"],["PATH","d"]]);
  assert.equal(img.attrs.src,"a");
  writes.length = 0;
  render(4, "b");
  assert.equal(frame.attrs.src,"b");
  assert.deepEqual(writes,[["IMG","src"],["IFRAME","src"]]);
  render(5, null);
  assert.equal(img.attrs.src,undefined);
  assert.equal(frame.attrs.src,undefined);
});
