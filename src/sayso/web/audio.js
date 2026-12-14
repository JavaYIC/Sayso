export const MAX_RECORD_SECONDS = 5 * 60;
export const MAX_AUDIO_BYTES = 8 * 1024 * 1024;

const MAX_IMPORT_SECONDS = 2 * 60;
const MAX_IMPORT_BYTES = 32 * 1024 * 1024;
const SAMPLE_RATE = 16000;
const PEAK_COUNT = 104;
const TRANSCRIPTION_CONTAINERS = { "audio/webm": "webm", "audio/ogg": "ogg" };

function pcmWav(bytes) {
  if (bytes.byteLength < 44) return false;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (view.getUint32(0) !== 0x52494646 || view.getUint32(8) !== 0x57415645) return false;

  for (let offset = 12; offset + 8 <= view.byteLength;) {
    const size = view.getUint32(offset + 4, true);
    if (offset + 8 + size > view.byteLength) break;
    if (view.getUint32(offset) === 0x666d7420) {
      return size >= 16 && view.getUint16(offset + 8, true) === 1;
    }
    offset += 8 + size + (size % 2);
  }
  return false;
}

function looksLikeMp3(bytes) {
  if (bytes[0] === 0x49 && bytes[1] === 0x44 && bytes[2] === 0x33) return true;
  return bytes[0] === 0xff
    && (bytes[1] & 0xe0) === 0xe0
    && (bytes[1] & 0x06) !== 0
    && (bytes[1] & 0x18) !== 0x08;
}

function describeWaveform(channels, length) {
  const peaks = Array.from({ length: PEAK_COUNT }, (_, index) => {
    const start = Math.floor(index * length / PEAK_COUNT);
    const end = Math.max(start + 1, Math.floor((index + 1) * length / PEAK_COUNT));
    let peak = 0;
    for (const samples of channels) {
      for (let sample = start; sample < end; sample++) {
        peak = Math.max(peak, Math.abs(samples[sample]));
      }
    }
    return peak;
  });
  const scale = Math.max(0.12, ...peaks);
  return peaks.map(peak => peak / scale);
}

function encodeWav(channels, length) {
  const byteLength = length * 2;
  const view = new DataView(new ArrayBuffer(44 + byteLength));
  view.setUint32(0, 0x52494646); // RIFF
  view.setUint32(4, 36 + byteLength, true);
  view.setUint32(8, 0x57415645); // WAVE
  view.setUint32(12, 0x666d7420); // fmt
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, SAMPLE_RATE, true);
  view.setUint32(28, SAMPLE_RATE * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  view.setUint32(36, 0x64617461); // data
  view.setUint32(40, byteLength, true);

  for (let index = 0; index < length; index++) {
    let mixed = 0;
    for (const samples of channels) mixed += samples[index];
    const sample = Math.max(-1, Math.min(1, mixed / channels.length));
    view.setInt16(44 + index * 2, sample * (sample < 0 ? 32768 : 32767), true);
  }
  return new Blob([view.buffer], { type: "audio/wav" });
}

async function prepareAudio(file, fromMicrophone, compactTransfer = false) {
  if (!file.size) throw Object.assign(new Error("音频为空。"), {code:"no_speech"});
  if (file.size > MAX_IMPORT_BYTES) throw new Error("文件超过 32 MB，请先截取一段。");

  const bytes = await file.arrayBuffer();
  const header = new Uint8Array(bytes);
  const format = pcmWav(header) ? "wav" : looksLikeMp3(header) ? "mp3" : null;
  let decoded;
  try {
    const context = new OfflineAudioContext(1, 1, SAMPLE_RATE);
    decoded = await context.decodeAudioData(bytes);
  } catch {
    throw new Error("无法读取这段音频。请试用 WAV 或 MP3 文件。");
  }

  const maxLength = (fromMicrophone ? MAX_RECORD_SECONDS : MAX_IMPORT_SECONDS) * SAMPLE_RATE;
  if (!fromMicrophone && decoded.length > maxLength) throw new Error("音频超过 2 分钟，请先截取一段。");
  if (!decoded.length) throw Object.assign(new Error("音频为空。"), {code:"no_speech"});

  // Trim the tail if the microphone's stop event arrives late.
  const length = Math.min(decoded.length, maxLength);
  const channels = Array.from({ length: decoded.numberOfChannels }, (_, index) => decoded.getChannelData(index));
  const peaks = describeWaveform(channels, length);
  const keepOriginal = format && file.size <= MAX_AUDIO_BYTES && length === decoded.length && !fromMicrophone;
  const blob = keepOriginal ? file.slice(0, file.size, format === "wav" ? "audio/wav" : "audio/mpeg") : encodeWav(channels, length);
  const compactFormat = TRANSCRIPTION_CONTAINERS[file.type.split(";", 1)[0]];
  const transcription = compactTransfer && compactFormat && file.size < blob.size
    && file.size <= MAX_AUDIO_BYTES && length === decoded.length
    ? { blob: file, format: compactFormat }
    : null;
  return {
    blob,
    format: keepOriginal ? format : "wav",
    duration: length / SAMPLE_RATE,
    peaks,
    transcription,
  };
}

export function decodeAudio(file) {
  return prepareAudio(file, false);
}

export function fileToBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(new Error("无法读取音频数据。"));
    reader.onabort = () => reject(new DOMException("已取消。", "AbortError"));
    reader.readAsDataURL(blob);
  });
}

function microphoneError(error) {
  if (error.name === "NotAllowedError" || error.name === "SecurityError") {
    return "麦克风权限未开启。请允许此应用访问麦克风，或导入音频。";
  }
  if (error.name === "NotFoundError") return "未找到麦克风。";
  if (error.name === "OverconstrainedError") return "所选麦克风不可用。请在设置中选择其他设备。";
  if (error.name === "NotReadableError") return "麦克风暂时不可用。请检查设备，或导入音频。";
  return "无法开始录音。请检查麦克风，或导入音频。";
}

export async function startRecording(onLevel = () => {}, deviceId = "", { compactTransfer = false } = {}) {
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder !== "function") {
    throw new Error("当前窗口无法录音，请导入音频。");
  }

  let stream;
  let recorder;
  try {
    const audio = deviceId ? { deviceId: { exact: deviceId } } : true;
    stream = await navigator.mediaDevices.getUserMedia({ audio });
    const mimeType = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"]
      .find(type => MediaRecorder.isTypeSupported(type));
    recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
  } catch (error) {
    stream?.getTracks().forEach(track => track.stop());
    throw new Error(microphoneError(error));
  }

  const chunks = [];
  let meterContext;
  let meterFrame;
  let stopTimer;
  let cancelled = false;
  let requestedStop = false;
  let released = false;

  function release() {
    if (released) return;
    released = true;
    clearTimeout(stopTimer);
    clearTimeout(meterFrame);
    stream.getTracks().forEach(track => track.stop());
    if (meterContext && meterContext.state !== "closed") {
      meterContext.close().catch(() => {});
    }
  }

  let rejectRecording;
  const recording = new Promise((resolve, reject) => {
    rejectRecording = reject;
    recorder.addEventListener("dataavailable", event => {
      if (!cancelled && event.data.size) chunks.push(event.data);
    });
    function interrupted() {
      if (cancelled) return;
      cancelled = true;
      chunks.length = 0;
      release();
      reject(new Error("录音中断。请重新录制。"));
    }
    recorder.addEventListener("error", interrupted, { once: true });
    for (const track of stream.getTracks()) {
      track.addEventListener?.("ended", () => {
        if (!requestedStop && !released) interrupted();
      }, { once: true });
    }
    recorder.addEventListener("stop", async () => {
      if (!requestedStop) return interrupted();
      release();
      if (cancelled) return;
      const audio = new Blob(chunks, { type: recorder.mimeType });
      chunks.length = 0;
      try {
        resolve(await prepareAudio(audio, true, compactTransfer));
      } catch (error) {
        reject(error);
      }
    }, { once: true });
  });
  // An unplugged microphone can reject before the UI asks to stop.
  recording.catch(() => {});

  function stopRecorder() {
    requestedStop = true;
    if (recorder.state !== "inactive") recorder.stop();
  }

  try {
    recorder.start(250);
  } catch (error) {
    release();
    rejectRecording(error);
    throw new Error(microphoneError(error));
  }
  stopTimer = setTimeout(stopRecorder, MAX_RECORD_SECONDS * 1000);

  // Audio metering is optional. Recording remains available without Web Audio playback.
  try {
    meterContext = new AudioContext();
    const analyser = meterContext.createAnalyser();
    analyser.fftSize = 512;
    meterContext.createMediaStreamSource(stream).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    const update = () => {
      if (recorder.state === "inactive") return;
      analyser.getFloatTimeDomainData(samples);
      let sum = 0;
      for (const sample of samples) sum += sample * sample;
      onLevel(Math.min(1, Math.sqrt(sum / samples.length) * 4));
      meterFrame = setTimeout(update, 60);
    };
    meterContext.resume().catch(() => {});
    update();
  } catch {
    if (meterContext && meterContext.state !== "closed") meterContext.close().catch(() => {});
  }

  return {
    finished: recording,
    stop() {
      stopRecorder();
      return recording;
    },
    cancel() {
      cancelled = true;
      chunks.length = 0;
      stopRecorder();
      release();
      rejectRecording(new DOMException("已取消。", "AbortError"));
    },
  };
}
