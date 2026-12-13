#!/usr/bin/env node
// JavaScript example producer for `open_timeline.adapters` (OCD-10c).
//
// One ES module, no dependencies. Run with `node js_producer.mjs`:
// it reads one strict JSON request from stdin and writes one strict
// JSON response to stdout; it uses no network and writes no files.
// Run it through adapters with an explicit Admission -- opening or
// rendering a document never runs it. `plain_producer.py` implements
// the identical algorithm, so equal requests give equal pixel and
// sample data (the JSON member order is the same too).
//
// Algorithm (integer arithmetic throughout; times are exact
// rationals parsed as BigInt num/den):
// - Base pixel: the `plate` slot frame at the same request index
//   when present, otherwise a generated pattern from the floored
//   local frame number and pixel column/row. A present `wash` slot
//   frame is averaged in per channel with floor division.
// - Controls: `tint` [r,g,b] added per channel and clamped to
//   [0,255] (default [0,0,0]); `alpha_value` appended when alpha is
//   requested, clamped to [0,255] (default 255); `audio_offset`
//   added to each audio sample, clamped to int16 (default 0).
// - Audio per requested time: `samples_per_frame` samples starting
//   at exact sample `time * samples_per_frame` -- the `score` slot
//   sample at that absolute index when present, otherwise
//   `L = ((index*3) % 251) - 125, R = -L` -- plus `audio_offset`.

import { readFileSync } from "node:fs";

// Strict JSON: duplicate object keys and non-finite numbers reject.
function parseStrict(text) {
  let i = 0;
  const fail = (message) => { throw new Error(`invalid JSON at ${i}: ${message}`); };
  function ws() {
    while (i < text.length && " \t\n\r".includes(text[i])) i += 1;
  }
  function parseString() {
    const start = i;
    i += 1; // opening quote
    while (i < text.length) {
      const ch = text[i];
      if (ch === "\\") { i += 2; continue; }
      if (ch === '"') { i += 1; return JSON.parse(text.slice(start, i)); }
      if (ch < " ") fail("control character in string");
      i += 1;
    }
    fail("unterminated string");
  }
  function parseValue() {
    ws();
    const ch = text[i];
    if (ch === "{") {
      i += 1;
      const out = {};
      const keys = new Set();
      ws();
      if (text[i] === "}") { i += 1; return out; }
      for (;;) {
        ws();
        if (text[i] !== '"') fail("expected an object key");
        const key = parseString();
        if (keys.has(key)) fail(`duplicate JSON key ${JSON.stringify(key)}`);
        keys.add(key);
        ws();
        if (text[i] !== ":") fail("expected ':'");
        i += 1;
        out[key] = parseValue();
        ws();
        if (text[i] === ",") { i += 1; continue; }
        if (text[i] === "}") { i += 1; return out; }
        fail("expected ',' or '}'");
      }
    }
    if (ch === "[") {
      i += 1;
      const out = [];
      ws();
      if (text[i] === "]") { i += 1; return out; }
      for (;;) {
        out.push(parseValue());
        ws();
        if (text[i] === ",") { i += 1; continue; }
        if (text[i] === "]") { i += 1; return out; }
        fail("expected ',' or ']'");
      }
    }
    if (ch === '"') return parseString();
    if (text.startsWith("true", i)) { i += 4; return true; }
    if (text.startsWith("false", i)) { i += 5; return false; }
    if (text.startsWith("null", i)) { i += 4; return null; }
    const match = /^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?/.exec(text.slice(i));
    if (!match) fail("expected a value");
    i += match[0].length;
    const value = Number(match[0]);
    if (!Number.isFinite(value)) fail("non-finite JSON number");
    return value;
  }
  const value = parseValue();
  ws();
  if (i !== text.length) fail("trailing data");
  return value;
}

const clamp = (value, low, high) => Math.max(low, Math.min(high, value));

function slot(request, name, family) {
  const found = (request.slot_inputs || {})[name];
  return found && found.family === family ? found : null;
}

function wire(amount, unit) {
  // amount is a BigInt fraction already reduced by the caller helper.
  return { num: amount.num.toString(), den: amount.den.toString(), unit };
}

function fractionOf(timeWire) {
  let num = BigInt(timeWire.num);
  let den = BigInt(timeWire.den);
  if (den < 0n) { num = -num; den = -den; }
  let a = num < 0n ? -num : num;
  let b = den;
  while (b !== 0n) { const r = a % b; a = b; b = r; }
  const gcd = a === 0n ? 1n : a;
  return { num: num / gcd, den: den / gcd };
}

function produce(request) {
  const width = request.geometry.width;
  const height = request.geometry.height;
  const controls = request.controls || {};
  const tint = controls.tint || [0, 0, 0];
  const alphaValue = clamp(Math.trunc(controls.alpha_value ?? 255), 0, 255);
  const audioOffset = Math.trunc(controls.audio_offset ?? 0);
  const plate = slot(request, "plate", "picture");
  const wash = slot(request, "wash", "picture");
  const score = slot(request, "score", "audio");
  const alpha = Boolean(request.alpha);
  const frames = request.times.map((timeWire, index) => {
    const moment = fractionOf(timeWire);
    const frameNumber = moment.num / moment.den; // nonnegative: floor
    const pixels = [];
    for (let position = 0; position < width * height; position += 1) {
      const column = BigInt(position % width);
      const row = BigInt(Math.floor(position / width));
      let base;
      if (plate && index < plate.frames.length) {
        base = [...plate.frames[index][position]];
      } else {
        base = [
          Number((frameNumber * 37n + column * 11n + row * 5n) % 256n),
          Number((frameNumber * 17n + column * 7n + row * 3n) % 256n),
          Number((frameNumber * 29n + column * 13n + row * 2n) % 256n),
        ];
      }
      if (wash && index < wash.frames.length) {
        const washPixel = wash.frames[index][position];
        base = base.map((value, c) => Math.floor((value + washPixel[c]) / 2));
      }
      const pixel = base.map((value, c) => clamp(value + Math.trunc(tint[c]), 0, 255));
      if (alpha) pixel.push(alphaValue);
      pixels.push(pixel);
    }
    return {
      time: timeWire, width, height,
      channels: alpha ? 4 : 3, pixels,
    };
  });
  let audio = null;
  if (request.audio_request) {
    const samplesPerFrame = request.audio_request.samples_per_frame;
    const segments = request.times.map((timeWire) => {
      const moment = fractionOf(timeWire);
      const start = Number((moment.num * BigInt(samplesPerFrame)) / moment.den);
      const samples = [];
      for (let step = 0; step < samplesPerFrame; step += 1) {
        const absolute = start + step;
        let left; let right;
        if (score && absolute < score.samples.length) {
          [left, right] = score.samples[absolute];
        } else {
          left = ((absolute * 3) % 251) - 125;
          right = -left;
        }
        samples.push([
          clamp(left + audioOffset, -32768, 32767),
          clamp(right + audioOffset, -32768, 32767),
        ]);
      }
      return {
        time: timeWire,
        start_sample: wire({ num: BigInt(start), den: 1n }, "samples"),
        samples,
      };
    });
    audio = {
      sample_rate: request.audio_request.sample_rate,
      samples_per_frame: samplesPerFrame,
      segments,
    };
  }
  return { schema_version: 0, producer: request.producer, frames, audio };
}

function main() {
  try {
    const request = parseStrict(readFileSync(0, "utf8"));
    process.stdout.write(`${JSON.stringify(produce(request))}\n`);
  } catch (error) {
    process.stderr.write(`js_producer: ${error.message}\n`);
    process.exitCode = 2;
  }
}

main();
