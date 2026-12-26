import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
const source = readFileSync(new URL("../studio.html", import.meta.url), "utf8")
  .split("<script>")[1]
  .split("</script>")[0];

function setup(denyMic = false) {
  let nodes = {},
    tracks = [],
    requests = 0,
    time = 0;
  const get = (id) =>
    (nodes[id] ??= {
      classList: { add() {}, remove() {} },
      removeAttribute() {},
      play: async () => {},
      pause() {},
    });
  class Stream {
    constructor(list) {
      this.list = list;
    }
    getTracks() {
      return this.list;
    }
    getVideoTracks() {
      return this.list;
    }
    getAudioTracks() {
      return this.list;
    }
  }
  function capture() {
    requests++;
    const track = {
      readyState: "live",
      stop() {
        this.readyState = "ended";
      },
    };
    tracks.push(track);
    return new Stream([track]);
  }
  class Recorder {
    static isTypeSupported() {
      return true;
    }
    constructor(input, opts) {
      this.mimeType = opts.mimeType;
      this.input = input;
    }
    start() {
      this.state = "recording";
    }
    pause() {
      this.state = "paused";
    }
    resume() {
      this.state = "recording";
    }
    stop() {
      this.state = "inactive";
      this.ondataavailable({ data: new Blob(["take"]) });
      this.onstop();
    }
  }
  runInNewContext(source, {
    navigator: {
      mediaDevices: {
        getDisplayMedia: async () => capture(),
        getUserMedia: async () => {
          if (denyMic) throw Error();
          return capture();
        },
      },
    },
    document: { getElementById: get },
    window: { MediaRecorder: Recorder, addEventListener() {} },
    MediaRecorder: Recorder,
    performance: { now: () => time },
    MediaStream: Stream,
    Blob,
    URL,
    setInterval() {},
    clearInterval() {},
    confirm: () => true,
  });
  return { get, tracks, requests: () => requests, advance: (n) => (time += n) };
}
test("capture starts on request, pauses, resumes and downloads locally", async () => {
  const { get, requests, tracks, advance } = setup();
  assert.equal(requests(), 0);
  get("mic").checked = true;
  await get("record").onclick();
  assert.equal(requests(), 2);
  advance(2200);
  get("pause").onclick();
  advance(5000);
  get("pause").onclick();
  advance(1200);
  get("stop").onclick();
  assert.equal(get("timer").textContent, "00:03");
  assert.ok(tracks.every((t) => t.readyState === "ended"));
  assert.match(get("save").href, /^blob:/);
  assert.match(get("save").download, /webm$/);
  assert.equal(get("video").src, get("save").href);
  get("save").onclick();
  await get("record").onclick();
  tracks[2].onended();
  assert.equal(get("state").textContent, "Review take");
  URL.revokeObjectURL(get("save").href);
});
test("denying microphone releases the shared tab", async () => {
  const { get, tracks } = setup(true);
  get("mic").checked = true;
  await get("record").onclick();
  assert.equal(tracks[0].readyState, "ended");
  assert.equal(get("record").disabled, false);
});
test("microphone is optional", async () => {
  const { get, tracks, requests } = setup();
  await get("record").onclick();
  assert.equal(requests(), 1);
  tracks[0].onended();
  assert.equal(get("save").hidden, false);
  URL.revokeObjectURL(get("save").href);
});
