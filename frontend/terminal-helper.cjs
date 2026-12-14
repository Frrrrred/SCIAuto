"use strict";
const readline = require("node:readline");
const pty = require(process.argv[2]);
const [, cols, rows] = process.argv.slice(3);
let term;
function start(program){
  term = pty.spawn(program[0], program.slice(1), {
  cols:Number(cols), rows:Number(rows), cwd:process.cwd(), env:process.env,
  useConpty:true, name:"xterm-256color"
});
term.onData(text=>process.stdout.write(JSON.stringify(text)+"\n"));
term.onExit(({exitCode}) => {
  term = null;
  channel.close();
  process.stdin.destroy();
  // ConPTY can leave a worker alive after onExit. Drain all queued output before leaving.
  process.stdout.write("", () => process.exit(exitCode));
});
}
const channel = readline.createInterface({input:process.stdin, terminal:false});
channel.on("line", line=>{
  const message = JSON.parse(line);
  if (message.kind==="start" && !term) return start(message.program);
  if (message.kind==="input") term.write(message.text);
  if (message.kind==="resize") term.resize(message.cols,message.rows);
});
channel.once("close", () => term?.kill());

