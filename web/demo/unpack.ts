/** node demo/unpack.ts <folder>: writes the recording as one small file per response, so that a page only loads its own. */
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { brotliDecompressSync } from "node:zlib";
import { fileOf, type Recording } from "./format.ts";

const folder = process.argv[2];
if (!folder) throw new Error("usage: node demo/unpack.ts <folder>");
const { bodies, ...index } = JSON.parse(brotliDecompressSync(readFileSync(new URL("recording.json.br", import.meta.url))).toString()) as Recording;
mkdirSync(folder, { recursive: true });
writeFileSync(`${folder}/index.json`, JSON.stringify(index));
bodies.forEach((body, position) => writeFileSync(`${folder}/${fileOf(position, index.responses[position]![1])}`, body));
console.log(`${Object.keys(index.requests).length} recorded requests, ${bodies.length} different answers`);
