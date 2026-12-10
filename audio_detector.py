import sys
import os
import math
import time
import queue
import threading
from collections import deque
import numpy as np
import sounddevice as sd
from scipy.signal import butter, sosfilt, resample_poly

try:
    from ai_edge_litert.interpreter import Interpreter
except ImportError:
    try:
        from tensorflow.lite.python.interpreter import Interpreter
    except ImportError:
        try:
            import tflite_runtime.interpreter as tflite
            Interpreter = tflite.Interpreter
        except ImportError:
            Interpreter = None

from app_paths import get_user_data_dir, get_resource_dir
BASE_DIR = get_user_data_dir()
RESOURCE_DIR = get_resource_dir()
try:
    from local_ai_audio import LocalAcousticFilter
except ImportError:
    LocalAcousticFilter = None


class AudioCryDetector:
    def __init__(self, model_path: str, device_index: int = None, sample_rate: int = 16000, 
                 cry_threshold: float = 0.30, cough_threshold: float = 0.25, choke_threshold: float = 0.20,
                 on_cry_callback=None, on_cough_callback=None, on_choke_callback=None, on_whimper_callback=None, audio_callback=None,
                 cry_alert_enabled: bool = True, cough_alert_enabled: bool = True, choke_alert_enabled: bool = True,
                 ai_enabled: bool = True):
        self.model_path = model_path
        self.sample_rate = sample_rate
        self.capture_sample_rate = sample_rate
        self.mic_connected = False
        self.cry_threshold = cry_threshold
        self.cough_threshold = cough_threshold
        self.choke_threshold = choke_threshold
        self.on_cry_callback = on_cry_callback
        self.on_cough_callback = on_cough_callback
        self.on_choke_callback = on_choke_callback
        self.on_whimper_callback = on_whimper_callback
        self.audio_callback = audio_callback
        self.device_index = device_index
        self.cry_alert_enabled = cry_alert_enabled
        self.cough_alert_enabled = cough_alert_enabled
        self.choke_alert_enabled = choke_alert_enabled
        self.ai_enabled = ai_enabled
        
        # Local Edge AI VAD Filter
        self.acoustic_filter = LocalAcousticFilter() if LocalAcousticFilter is not None else None
        
        # Audio buffer (holds 15600 samples = ~0.975s for YAMNet)
        self.buffer_size = 15600
        self.audio_buffer = np.zeros(self.buffer_size, dtype=np.float32)
        self.lock = threading.Lock()
        
        # Bộ lọc thông dải Butterworth bậc 4 [250 Hz - 3800 Hz]:
        # Loại bỏ hoàn toàn tiếng ù quạt máy / điều hòa (< 200 Hz) và nhiễu tần số cao
        self.bp_sos = butter(4, [250.0, 3800.0], btype="bandpass", fs=self.sample_rate, output="sos")
        
        # Status variables
        self.current_volume = 0.0
        self.ambient_db = 35.0
        self.noise_status_vi = "Yên tĩnh lý tưởng (Chuẩn AAP < 50 dB)"
        self.raw_cry_probability = 0.0
        self.cry_probability = 0.0
        self.cough_probability = 0.0
        self.choke_probability = 0.0
        self.cry_consecutive_frames = 0
        self.top_sound_label = "Yên tĩnh"
        self.is_running = False
        self.stream = None
        self.worker_thread = None

        # Bộ thông dịch 5 nguyên nhân tiếng khóc (v3.0 — 0% CPU khi bé không khóc)
        try:
            from cry_classifier import InfantCryTranslator
            self.cry_translator = InfantCryTranslator(sample_rate=self.sample_rate)
        except Exception:
            self.cry_translator = None
        self.last_cry_translation = None
        self.cry_context_provider = None
        self._last_cry_translate_ts = 0.0

        # --- BỘ TÍCH LŨY ÂM HỌC & PHÂN BIỆT Ọ Ẹ VS KHÓC (Acoustic Temporal Accumulator) ---
        # Ngưỡng thời gian tối thiểu (giây) khóc liên tục để loại trừ hoàn toàn các tiếng ọ ẹ sinh lý 1-2 tiếng
        self.min_sustained_cry_seconds = 4.0
        self.cry_start_time = None
        self.continuous_cry_seconds = 0.0
        self.last_sound_active_time = 0.0
        self.last_cry_callback_trigger_time = 0.0
        self.last_cough_callback_time = 0.0
        self.last_choke_callback_time = 0.0
        self.whimper_history = deque(maxlen=30)         # Lưu timestamp các lần ọ ẹ ngắn (< 4s) trong 60s
        self.acoustic_sliding_window = deque(maxlen=24) # Bộ đệm 12 giây gần nhất (@ 2Hz) để tính duty-cycle & xu hướng âm lượng
        self.acoustic_event_log = deque(maxlen=40)      # Nhật ký tiến trình âm thanh gần nhất chuyển cho Gemini thẩm định
        
        # Target classes in YAMNet (0-indexed)
        # 11: Screaming, 19: Crying, sobbing, 20: Baby cry, infant cry, 21: Whimper, 22: Wail, moan
        self.target_classes = [11, 19, 20, 21, 22]
        # Nhóm Ho: CHỈ lấy class 42 (Cough - tiếng ho thực sự).
        # Loại bỏ class 43 (Throat clearing) và class 37 (Wheeze) để không bắt nhầm tiếng hắng giọng nhẹ hay thở dài.
        self.cough_classes = [42]
        # Nhóm Sặc Sữa & Nguy Cơ Ngạt: Chỉ giữ class 39 (Gasp - thở hắt/ngộp thở); loại bỏ 34 (Grunt) và 41 (Snort) về nhóm sinh lý
        self.choke_classes = [39]
        self.physiological_classes = [34, 41]
        # Speech & vocal classes (tiếng người lớn nói chuyện, dỗ bé)
        self.speech_classes = [0, 1, 2, 3, 5, 65]
        # Laughter / Giggle / Baby laughter (13, 14, 15, 16)
        self.laughter_classes = [13, 14, 15, 16]
        # Music / Lullaby / Singing (24, 25, 132, 133)
        self.music_classes = [24, 25, 132, 133]
        
        # Load YAMNet labels
        self.labels = self._load_labels()

        # Ưu tiên nạp YAMNet ONNX (100% Apache 2.0, chạy đồng nhất Windows/Mac/Linux qua ONNX Runtime)
        self.onnx_session = None
        self.onnx_input_name = None
        self.onnx_input_rank = 1
        self._mel_fb = None
        self.interpreter = None

        onnx_path = os.path.join(RESOURCE_DIR, "models", "yamnet.onnx")
        if self.model_path and str(self.model_path).lower().endswith(".onnx") and os.path.exists(self.model_path):
            onnx_path = self.model_path
        if os.path.exists(onnx_path):
            try:
                import onnxruntime as ort
                self.onnx_session = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
                inp = self.onnx_session.get_inputs()[0]
                self.onnx_input_name = inp.name
                self.onnx_input_rank = len(inp.shape)
                if self.onnx_input_rank == 4:
                    self._mel_fb = self._build_yamnet_mel_filterbank(sample_rate=self.sample_rate)
                print(f"[AudioDetector] ✅ Đã kích hoạt YAMNet ONNX Runtime ({onnx_path}, input_rank={self.onnx_input_rank})")
            except Exception as e:
                print(f"[AudioDetector] ⚠️ Không thể nạp YAMNet ONNX (chuyển sang TFLite dự phòng): {e}")
                self.onnx_session = None

        # Fallback: Initialize TFLite Interpreter nếu ONNX không khả dụng
        if self.onnx_session is None and Interpreter is not None:
            try:
                self.interpreter = Interpreter(model_path=self.model_path)
                self.interpreter.allocate_tensors()
                self.input_details = self.interpreter.get_input_details()
                self.output_details = self.interpreter.get_output_details()
            except Exception as e:
                print(f"[AudioDetector] Warning: Could not initialize TFLite model: {e}")
                self.interpreter = None

    @staticmethod
    def _build_yamnet_mel_filterbank(sample_rate: int = 16000, n_fft: int = 512, n_mels: int = 64,
                                     fmin: float = 125.0, fmax: float = 7500.0) -> np.ndarray:
        """Tạo ma trận lọc Mel (257, 64) chuẩn Google YAMNet (16kHz, 125-7500Hz)."""
        def _hz_to_mel(hz):
            return 1127.0 * np.log(1.0 + hz / 700.0)

        n_bins = n_fft // 2 + 1
        freqs = np.linspace(0.0, sample_rate / 2.0, n_bins)
        mel_pts = np.linspace(_hz_to_mel(fmin), _hz_to_mel(fmax), n_mels + 2)
        fb = np.zeros((n_bins, n_mels), dtype=np.float32)
        mel_freqs = _hz_to_mel(freqs)
        for m in range(n_mels):
            lo, mid, hi = mel_pts[m], mel_pts[m + 1], mel_pts[m + 2]
            up = (mel_freqs - lo) / max(1e-6, mid - lo)
            dn = (hi - mel_freqs) / max(1e-6, hi - mid)
            fb[:, m] = np.maximum(0.0, np.minimum(up, dn))
        return fb

    def _waveform_to_yamnet_patch(self, waveform: np.ndarray) -> np.ndarray:
        """Chuyển waveform 16kHz (15600 mẫu) sang log-mel patch [1, 1, 96, 64] chuẩn YAMNet ONNX."""
        wav = np.asarray(waveform, dtype=np.float32)
        win_len = 400
        hop_len = 160
        n_fft = 512
        n_frames = 96
        min_len = win_len + (n_frames - 1) * hop_len
        if len(wav) < min_len:
            wav = np.pad(wav, (0, min_len - len(wav)))
        else:
            wav = wav[-min_len:]
        window = np.hanning(win_len).astype(np.float32)
        idx = np.arange(win_len)[None, :] + np.arange(n_frames)[:, None] * hop_len
        frames = wav[idx] * window[None, :]
        mag = np.abs(np.fft.rfft(frames, n=n_fft, axis=1)).astype(np.float32)
        mel = np.dot(mag, self._mel_fb)
        log_mel = np.log(mel + 0.001).astype(np.float32)
        return log_mel[None, None, :, :]

    def _infer_yamnet(self, waveform: np.ndarray):
        """Chạy inference YAMNet qua ONNX Runtime (ưu tiên) hoặc TFLite dự phòng -> trả về vector 521 lớp."""
        if self.onnx_session is not None:
            if self.onnx_input_rank == 4:
                inp = self._waveform_to_yamnet_patch(waveform)
            else:
                inp = np.asarray(waveform, dtype=np.float32)
            out = self.onnx_session.run(None, {self.onnx_input_name: inp})[0]
            out_arr = np.asarray(out, dtype=np.float32)
            return out_arr[0] if out_arr.ndim > 1 else out_arr
        if self.interpreter is not None:
            self.interpreter.set_tensor(self.input_details[0]["index"], waveform)
            self.interpreter.invoke()
            return self.interpreter.get_tensor(self.output_details[0]["index"])[0]
        return None

    def _load_labels(self):
        try:
            csv_path = os.path.join(RESOURCE_DIR, "models", "yamnet_class_map.csv")
            with open(csv_path, encoding="utf-8") as f:
                import csv
                return [r["display_name"] for r in csv.DictReader(f)]
        except Exception:
            return ["Sound"] * 521

    def _audio_callback(self, indata, frames, time_info, status):
        """Called by sounddevice for each chunk of incoming microphone audio."""
        if status:
            pass
        # Convert to 1D float32 mono
        audio_mono = (indata[:, 0] if indata.ndim > 1 else indata).astype(np.float32, copy=False)
        # Resample to model sample_rate (16kHz) if Windows/hardware driver captured at native rate (e.g. 44.1kHz/48kHz)
        cap_sr = int(getattr(self, "capture_sample_rate", self.sample_rate) or self.sample_rate)
        if cap_sr != self.sample_rate and len(audio_mono) > 0:
            try:
                g = math.gcd(int(self.sample_rate), cap_sr)
                audio_mono = resample_poly(audio_mono, int(self.sample_rate) // g, cap_sr // g).astype(np.float32)
            except Exception:
                target_len = max(1, int(round(len(audio_mono) * self.sample_rate / cap_sr)))
                audio_mono = np.interp(
                    np.linspace(0, len(audio_mono) - 1, target_len),
                    np.arange(len(audio_mono)),
                    audio_mono
                ).astype(np.float32)
        # Calculate instant volume (RMS)
        rms = float(np.sqrt(np.mean(audio_mono ** 2))) if len(audio_mono) > 0 else 0.0
        
        with self.lock:
            self.current_volume = rms
            # Shift buffer left and append new samples
            n = len(audio_mono)
            if n >= self.buffer_size:
                self.audio_buffer = audio_mono[-self.buffer_size:].astype(np.float32)
            else:
                self.audio_buffer = np.roll(self.audio_buffer, -n)
                self.audio_buffer[-n:] = audio_mono.astype(np.float32)

            # Phát âm thanh thời gian thực (16-bit PCM) cho người nghe qua Web
            if getattr(self, "audio_subscribers", None):
                pcm_bytes = (np.clip(audio_mono, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
                for q in self.audio_subscribers:
                    if not q.full():
                        q.put_nowait(pcm_bytes)

        if self.audio_callback:
            self.audio_callback(audio_mono)

    def subscribe_audio(self):
        """Đăng ký kênh nhận luồng âm thanh phòng bé thời gian thực."""
        q = queue.Queue(maxsize=100)
        with self.lock:
            if not hasattr(self, "audio_subscribers"):
                self.audio_subscribers = []
            self.audio_subscribers.append(q)
        return q

    def unsubscribe_audio(self, q):
        """Hủy đăng ký nhận luồng âm thanh."""
        with self.lock:
            if hasattr(self, "audio_subscribers") and q in self.audio_subscribers:
                self.audio_subscribers.remove(q)

    @staticmethod
    def _calibrate_cry(raw_score: float) -> float:
        """Chuẩn hóa xác suất khóc của trẻ từ đầu ra sigmoid của YAMNet:
        - raw <= 0.10: Nhiễu nền phòng / tiếng nói chuyện nhẹ / tiếng thở dài -> Khóa cứng 0%
        - 0.10 -> 0.20: Bé cựa mình / rên nhẹ -> 5% -> 25% (dưới ngưỡng báo động 30%)
        - 0.20 -> 0.35: Bé bắt đầu khóc / khóc rõ -> 30% -> 75%
        - >= 0.35: Bé khóc to / gào thét -> 75% -> 100%
        """
        if raw_score <= 0.10:
            return 0.0
        elif raw_score <= 0.20:
            return 0.05 + (raw_score - 0.10) / 0.10 * 0.20
        elif raw_score <= 0.35:
            return 0.30 + (raw_score - 0.20) / 0.15 * 0.45
        else:
            return min(1.0, 0.75 + (raw_score - 0.35) * 0.8)

    @staticmethod
    def _calibrate_cough(raw_score: float, vol: float = 0.0, is_vocalizing: bool = False) -> float:
        # Nếu bé đang ê a, ọ ẹ, đòi sữa, khóc hoặc âm lượng quá nhỏ (< 0.022) -> Triệt tiêu hoàn toàn điểm ho
        if is_vocalizing or vol < 0.022:
            return 0.0
        # Tiếng ho thực sự của trẻ sơ sinh bắt buộc Class 42 (Cough) >= 0.20
        if raw_score <= 0.20:
            return 0.0
        elif raw_score <= 0.48:
            return (raw_score - 0.20) / 0.28 * 0.65
        else:
            return min(1.0, 0.65 + (raw_score - 0.48) * 1.0)

    @staticmethod
    def _calibrate_choke(raw_score: float) -> float:
        if raw_score <= 0.035:
            return 0.0
        elif raw_score <= 0.18:
            return (raw_score - 0.035) / 0.145 * 0.70
        else:
            return min(1.0, 0.70 + (raw_score - 0.18) * 1.0)

    def _inference_loop(self):
        """Background thread running YAMNet inference 2 times per second with DSP Bandpass & Envelope Follower."""
        while self.is_running:
            if not getattr(self, "ai_enabled", True):
                time.sleep(1.0)
                continue
            if getattr(self, "eco_camera_mode", False):
                time.sleep(0.5)
                continue
            start_time = time.time()
            with self.lock:
                waveform = self.audio_buffer.copy()

            # Lọc thông dải [250Hz - 3800Hz] loại bỏ tiếng quạt / điều hòa tần số thấp
            try:
                filtered_wave = sosfilt(self.bp_sos, waveform).astype(np.float32)
            except Exception:
                filtered_wave = waveform

            # Đo độ lớn âm thanh thực tế trên dải tần giọng người/trẻ sơ sinh
            vol = float(np.sqrt(np.mean(filtered_wave ** 2)))
            self.current_volume = vol

            # Chỉ chạy inference khi năng lượng âm thanh vượt ngưỡng nền yên tĩnh và model đã sẵn sàng
            if vol > 0.0035 and (self.onnx_session is not None or self.interpreter is not None):
                try:
                    scores = self._infer_yamnet(waveform)
                    if scores is None:
                        continue

                    # Điểm số thô của các nhóm âm thanh trong phòng ngủ
                    raw_cry = float(max(scores[c] for c in self.target_classes))
                    infant_cry = float(scores[20])   # YAMNet class 20: Baby cry, infant cry
                    raw_scream = float(scores[11])   # YAMNet class 11: Screaming
                    raw_whimper = float(scores[21])  # YAMNet class 21: Whimper (tiếng ọ ẹ / khóc thút thít)
                    raw_grunt = float(max(scores[34], scores[41]))  # YAMNet class 34 (Grunt) & 41 (Snort) - âm thanh sinh lý
                    raw_cough = float(max(scores[c] for c in self.cough_classes))
                    raw_choke = float(max(scores[c] for c in self.choke_classes))
                    raw_speech = float(max(scores[c] for c in self.speech_classes))
                    raw_laugh = float(max(scores[c] for c in self.laughter_classes))
                    raw_music = float(max(scores[c] for c in self.music_classes))

                    self.raw_cry_probability = raw_cry
                    now_t = time.time()

                    # BỘ LỌC CHỐNG BÁO ĐỘNG GIẢ TIẾNG NGƯỜI LỚN NÓI CHUYỆN:
                    is_adult_speech = (raw_speech >= 0.20) and (raw_speech >= raw_cry * 0.88) and (infant_cry < 0.12)
                    if not is_adult_speech and getattr(self, "acoustic_filter", None) is not None and self.acoustic_filter.is_ready():
                        vad_chunk = waveform[:512] if len(waveform) >= 512 else np.pad(waveform, (0, 512 - len(waveform)))
                        vad_res = self.acoustic_filter.process_audio_chunk(vad_chunk)
                        if vad_res.get("adult_speaking") and infant_cry < 0.16:
                            is_adult_speech = True

                    if is_adult_speech:
                        cal_cry = 0.0
                        cal_cough = 0.0
                        cal_choke = 0.0
                        is_genuine_cry_sound = False
                        is_whimper_sound = False
                        self.cry_consecutive_frames = 0
                        self.continuous_cry_seconds = 0.0
                        self.cry_start_time = None
                        self.cry_probability = max(0.0, self.cry_probability - 0.08)
                        self.cough_probability = max(0.0, self.cough_probability - 0.08)
                        self.choke_probability = max(0.0, self.choke_probability - 0.08)
                    else:
                        is_vocal_baby = (raw_whimper >= 0.08 or infant_cry >= 0.08 or raw_grunt >= 0.09 or scores[22] >= 0.08)
                        cal_cry = self._calibrate_cry(raw_cry)
                        cal_cough = self._calibrate_cough(raw_cough, vol=vol, is_vocalizing=is_vocal_baby)
                        cal_choke = self._calibrate_choke(raw_choke)
                        is_genuine_cry_sound = (cal_cry >= self.cry_threshold or infant_cry >= 0.14 or raw_scream >= 0.18)
                        is_whimper_sound = (raw_whimper >= 0.12 or raw_grunt >= 0.12 or (0.10 <= cal_cry < self.cry_threshold))

                        if is_genuine_cry_sound or is_whimper_sound:
                            if self.cry_start_time is None:
                                self.cry_start_time = now_t
                            self.continuous_cry_seconds = now_t - self.cry_start_time
                            self.last_sound_active_time = now_t

                            if is_genuine_cry_sound:
                                self.cry_consecutive_frames += 1
                            else:
                                self.cry_consecutive_frames = max(0, self.cry_consecutive_frames - 1)
                        else:
                            # Frame này yên tĩnh hoặc không phát hiện âm thanh khóc
                            if self.cry_start_time is not None:
                                silence_gap = now_t - self.last_sound_active_time
                                if silence_gap > 1.2:
                                    # Kết thúc chuỗi âm thanh: Đánh giá độ dài đợt âm thanh vừa qua
                                    total_sound_dur = self.last_sound_active_time - self.cry_start_time
                                    if 0.4 <= total_sound_dur < self.min_sustained_cry_seconds:
                                        # BÉ CHỈ Ọ Ẹ 1-2 TIẾNG RỒI TỰ NÍN (Sinh lý REM) -> Lưu log, tuyệt đối không báo động!
                                        self.whimper_history.append(now_t)
                                        whimper_entry = {
                                            "time": time.strftime("%H:%M:%S"),
                                            "epoch": now_t,
                                            "type": "whimper",
                                            "duration_seconds": round(total_sound_dur, 1),
                                            "volume": round(vol, 4),
                                            "peak_cry_prob": round(float(self.cry_probability), 2),
                                            "note": f"Bé ọ ẹ nhẹ {total_sound_dur:.1f}s (Cựa mình REM, tự ngủ lại)"
                                        }
                                        self.acoustic_event_log.append(whimper_entry)
                                        print(f"[AudioDetector] 👶 Bé vừa ọ ẹ nhẹ {total_sound_dur:.1f}s (Sinh lý REM, không báo động)")
                                        if self.on_whimper_callback:
                                            try:
                                                self.on_whimper_callback(whimper_entry)
                                            except Exception as we:
                                                print(f"[AudioDetector] Lỗi on_whimper_callback: {we}")
                                    self.cry_start_time = None
                                    self.continuous_cry_seconds = 0.0
                                    self.cry_consecutive_frames = 0

                    # --- BỘ TÍNH TOÁN CỬA SỔ TRƯỢT 12 GIÂY & DUTY-CYCLE & XU HƯỚNG ÂM LƯỢNG ---
                    self.acoustic_sliding_window.append({
                        "timestamp": now_t,
                        "is_cry": is_genuine_cry_sound if not is_adult_speech else False,
                        "is_whimper": is_whimper_sound if not is_adult_speech else False,
                        "vol": vol,
                        "cal_cry": cal_cry
                    })
                    cry_frames_12s = sum(1 for f in self.acoustic_sliding_window if f.get("is_cry"))
                    duty_cycle_12s = cry_frames_12s / max(1, len(self.acoustic_sliding_window))
                    whimpers_60s = sum(1 for t in self.whimper_history if (now_t - t) <= 60.0)

                    # Đánh giá xu hướng biên độ âm lượng (RMS envelope trend)
                    if len(self.acoustic_sliding_window) >= 8:
                        r_vols = [f["vol"] for f in list(self.acoustic_sliding_window)[-4:]]
                        o_vols = [f["vol"] for f in list(self.acoustic_sliding_window)[:-4]]
                        avg_r = sum(r_vols) / len(r_vols)
                        avg_o = sum(o_vols) / len(o_vols)
                        if avg_r > avg_o * 1.35 and avg_r > 0.02:
                            vol_trend = "leo thang dồn dập (escalating)"
                        elif avg_r < avg_o * 0.70:
                            vol_trend = "giảm dần / lắng dịu (decaying)"
                        else:
                            vol_trend = "ổn định (stable)"
                    else:
                        vol_trend = "khởi phát (initial)"

                    # --- PEAK-HOLD ENVELOPE FOLLOWER ---
                    if cal_cry > self.cry_probability:
                        self.cry_probability = 0.80 * cal_cry + 0.20 * self.cry_probability
                    else:
                        self.cry_probability = max(0.0, self.cry_probability - 0.06)
                        if self.cry_probability < 0.05:
                            self.cry_probability = 0.0

                    if cal_cough > self.cough_probability:
                        self.cough_probability = 0.85 * cal_cough + 0.15 * self.cough_probability
                    else:
                        self.cough_probability = max(0.0, self.cough_probability - 0.05)
                        if self.cough_probability < 0.05:
                            self.cough_probability = 0.0

                    if cal_choke > self.choke_probability:
                        self.choke_probability = 0.85 * cal_choke + 0.15 * self.choke_probability
                    else:
                        self.choke_probability = max(0.0, self.choke_probability - 0.05)
                        if self.choke_probability < 0.05:
                            self.choke_probability = 0.0

                    # --- XÁC ĐỊNH TRẠNG THÁI & GÁN NHÃN ÂM THANH PHÒNG NGỦ CHÍNH XÁC ---
                    is_sustained_crying = (self.continuous_cry_seconds >= self.min_sustained_cry_seconds) or (duty_cycle_12s >= 0.50 and self.continuous_cry_seconds >= 3.0)

                    if is_adult_speech:
                        top_label = "Tiếng trò chuyện"
                    elif is_sustained_crying:
                        top_label = "Bé đang khóc dồn dập" if (vol >= 0.025 or infant_cry >= 0.18 or raw_scream >= 0.20) else "Bé khóc thút thít dai dẳng"
                    elif self.continuous_cry_seconds > 0.0:
                        top_label = f"Bé ọ ẹ / cựa mình ({self.continuous_cry_seconds:.1f}s)"
                    elif is_vocal_baby:
                        if infant_cry >= 0.10:
                            top_label = "Bé ọ ẹ / đòi sữa"
                        elif raw_whimper >= 0.10:
                            top_label = "Bé ê a / đòi sữa"
                        else:
                            top_label = "Bé ọ ẹ / rặn sinh lý"
                    elif self.choke_probability >= self.choke_threshold or raw_choke >= 0.16:
                        if scores[39] >= 0.10:
                            top_label = "Tiếng thở hắt / sặc sữa"
                        elif scores[41] >= 0.12:
                            top_label = "Tiếng khụt khịt / sữa lên mũi"
                        else:
                            top_label = "Tiếng rặn ọ ẹ / khó chịu"
                    elif self.cough_probability >= self.cough_threshold and not is_vocal_baby and vol >= 0.022:
                        top_label = "Tiếng ho của bé"
                    elif scores[43] >= 0.18:
                        top_label = "Tiếng hắng giọng / khẹc họng"
                    elif raw_laugh >= 0.25:
                        top_label = "Tiếng bé cười"
                    elif raw_speech >= 0.22:
                        top_label = "Tiếng trò chuyện"
                    elif raw_music >= 0.25:
                        top_label = "Nhạc ru ngủ"
                    elif vol < 0.012:
                        top_label = "Yên tĩnh"
                    else:
                        top_label = "Tiếng động nhẹ trong phòng"

                    self.top_sound_label = top_label

                    # --- KÍCH HOẠT CALLBACK THẨM ĐỊNH TIẾNG KHÓC ---
                    # Chỉ kích hoạt khi thỏa mãn tính liên tục / chu kỳ dồn dập (loại bỏ dứt điểm tiếng ọ ẹ 1-2 tiếng)
                    if self.cry_alert_enabled and is_sustained_crying and self.cry_probability >= self.cry_threshold and self.on_cry_callback:
                        if (now_t - self.last_cry_callback_trigger_time) >= 15.0:
                            self.last_cry_callback_trigger_time = now_t
                            cry_telemetry = {
                                "cry_probability": round(float(self.cry_probability), 3),
                                "raw_cry": round(float(raw_cry), 3),
                                "infant_cry": round(float(infant_cry), 3),
                                "whimper_score": round(float(raw_whimper), 3),
                                "grunt_score": round(float(raw_grunt), 3),
                                "volume": round(float(vol), 4),
                                "volume_pct": round(float(vol * 100), 1),
                                "continuous_seconds": round(float(self.continuous_cry_seconds), 1),
                                "duty_cycle_12s": round(float(duty_cycle_12s * 100), 1),
                                "recent_whimpers_60s": int(whimpers_60s),
                                "volume_trend": vol_trend,
                                "top_label": top_label,
                                "summary": f"Khóc duy trì {self.continuous_cry_seconds:.1f}s, chu kỳ {duty_cycle_12s*100:.0f}%, âm lượng {vol*100:.1f}% ({vol_trend}), {whimpers_60s} lần ọ ẹ trong 60s"
                            }
                            self.acoustic_event_log.append({
                                "time": time.strftime("%H:%M:%S"),
                                "epoch": now_t,
                                "type": "cry_sustained",
                                "duration_seconds": round(float(self.continuous_cry_seconds), 1),
                                "volume": round(float(vol), 4),
                                "note": top_label
                            })
                            # Thông dịch 5 nguyên nhân tiếng khóc (v3.0 — kết hợp âm học + ngữ cảnh hệ sinh thái)
                            if self.cry_translator is not None and (now_t - self._last_cry_translate_ts) >= 8.0:
                                try:
                                    ctx = self.cry_context_provider() if callable(self.cry_context_provider) else {}
                                    tr = self.cry_translator.classify(filtered_wave, context=ctx)
                                    self.last_cry_translation = tr
                                    self._last_cry_translate_ts = now_t
                                    cry_telemetry["cry_translation"] = tr
                                except Exception as te:
                                    print(f"[AudioDetector] ⚠️ Lỗi thông dịch tiếng khóc: {te}")
                            # Chuyển đầy đủ dữ liệu âm học cho bộ điều phối thẩm định
                            try:
                                self.on_cry_callback(cry_telemetry)
                            except TypeError:
                                # Tương thích ngược nếu callback cũ nhận (prob, vol, label)
                                self.on_cry_callback(self.cry_probability, vol, top_label)

                    if self.cough_alert_enabled and self.cough_probability >= self.cough_threshold and self.on_cough_callback:
                        if (now_t - self.last_cough_callback_time) >= 20.0:
                            self.last_cough_callback_time = now_t
                            self.on_cough_callback(self.cough_probability, vol, top_label)

                    if self.choke_alert_enabled and self.choke_probability >= self.choke_threshold and self.on_choke_callback:
                        if (now_t - self.last_choke_callback_time) >= 30.0:
                            self.last_choke_callback_time = now_t
                            self.on_choke_callback(self.choke_probability, vol, top_label)

                except Exception as e:
                    print(f"[AudioDetector] Inference error: {e}")
            else:
                now_t = time.time()
                if self.cry_start_time is not None:
                    silence_gap = now_t - self.last_sound_active_time
                    if silence_gap > 1.2:
                        total_sound_dur = self.last_sound_active_time - self.cry_start_time
                        if 0.4 <= total_sound_dur < self.min_sustained_cry_seconds:
                            self.whimper_history.append(now_t)
                            wh_item = {
                                "time": time.strftime("%H:%M:%S"),
                                "epoch": now_t,
                                "type": "whimper",
                                "duration_seconds": round(total_sound_dur, 1),
                                "volume": round(float(vol), 4),
                                "note": f"Bé ọ ẹ nhẹ {total_sound_dur:.1f}s (Sinh lý REM)"
                            }
                            self.acoustic_event_log.append(wh_item)
                            if self.on_whimper_callback:
                                try:
                                    self.on_whimper_callback(wh_item)
                                except Exception as we:
                                    print(f"[AudioDetector] Lỗi on_whimper_callback: {we}")
                        self.cry_start_time = None
                        self.continuous_cry_seconds = 0.0
                self.cry_consecutive_frames = 0
                self.cry_probability = max(0.0, self.cry_probability - 0.05)
                self.cough_probability = max(0.0, self.cough_probability - 0.05)
                self.choke_probability = max(0.0, self.choke_probability - 0.05)
                self.top_sound_label = "Yên tĩnh"

            # Sleep remaining time to maintain ~2Hz frequency
            elapsed = time.time() - start_time
            time.sleep(max(0.1, 0.5 - elapsed))

    def _rank_input_candidates(self, preferred_device=None):
        """Sắp xếp danh sách Micro khả dụng theo độ ưu tiên (hỗ trợ cả Windows MME/WASAPI/WDM-KS và macOS CoreAudio)."""
        try:
            all_devs = list(sd.query_devices())
            hostapis = list(sd.query_hostapis())
        except Exception as e:
            print(f"[AudioDetector] ⚠️ Không thể truy vấn danh sách thiết bị âm thanh: {e}")
            return []

        candidates = []
        seen = set()

        def _add(idx):
            if idx is None or idx in seen:
                return
            if 0 <= idx < len(all_devs) and all_devs[idx].get("max_input_channels", 0) > 0:
                seen.add(idx)
                candidates.append((idx, all_devs[idx]))

        # 1. Thiết bị người dùng chỉ định (nếu có hỗ trợ input)
        if preferred_device is not None:
            try:
                p_idx = int(preferred_device)
                if 0 <= p_idx < len(all_devs) and all_devs[p_idx].get("max_input_channels", 0) > 0:
                    _add(p_idx)
                else:
                    name = all_devs[p_idx].get("name", p_idx) if 0 <= p_idx < len(all_devs) else p_idx
                    print(f"[AudioDetector] ⚠️ Cổng âm thanh {p_idx} ({name}) không hỗ trợ đầu vào Micro (0 input). Đang tự động chuyển sang Micro hợp lệ...")
            except Exception:
                pass

        # 2. Thiết bị input mặc định của hệ điều hành
        try:
            default_dev = sd.default.device[0]
            if isinstance(default_dev, (int, np.integer)) and int(default_dev) >= 0:
                _add(int(default_dev))
        except Exception:
            pass

        # 3. Chấm điểm thông minh các thiết bị còn lại (ưu tiên Micro thật & MME/WASAPI/DirectSound trước WDM-KS/Bluetooth ảo)
        scored = []
        for idx, dev in enumerate(all_devs):
            if idx in seen or dev.get("max_input_channels", 0) <= 0:
                continue
            name = str(dev.get("name", ""))
            name_low = name.lower()
            api_name = ""
            try:
                api_name = str(hostapis[dev.get("hostapi", 0)].get("name", "")).lower()
            except Exception:
                pass

            score = 0
            # Ưu tiên Host API ổn định trên Windows
            if "wasapi" in api_name or "mme" in api_name or "directsound" in api_name or "core audio" in api_name:
                score += 40
            elif "wdm-ks" in api_name:
                score += 5

            # Ưu tiên Webcam Mic & Micro thật
            if any(k in name_low for k in ("brio", "webcam", "camera")):
                score += 35
            if any(k in name_low for k in ("microphone", "mic array", "dmic", "usb audio", "micro")):
                score += 30
            if "array" in name_low:
                score += 5

            # Hạ ưu tiên thiết bị ảo / loopback / Bluetooth Hands-Free thường bị ngắt kết nối trên WDM-KS
            if any(k in name_low for k in ("bthhfenum", "hands-free", "headset", "stereo mix", "pc speaker", "what u hear", "loopback")):
                score -= 50
            if name_low.strip() in ("input ()", "input"):
                score -= 30

            scored.append((score, idx))

        scored.sort(key=lambda x: (-x[0], x[1]))
        for _, idx in scored:
            _add(idx)

        return candidates

    def _try_open_stream_on_device(self, dev_idx: int, dev_info: dict):
        """Thử mở InputStream trên 1 thiết bị với 16kHz trước, sau đó fallback sang native sample_rate & stereo/mono."""
        max_in = max(1, int(dev_info.get("max_input_channels", 1)))
        default_sr = int(round(float(dev_info.get("default_samplerate", self.sample_rate) or self.sample_rate)))

        rates = [self.sample_rate]
        if default_sr not in rates and default_sr >= 8000:
            rates.append(default_sr)
        for fallback_sr in (48000, 44100):
            if fallback_sr not in rates:
                rates.append(fallback_sr)

        channel_opts = [1]
        if max_in >= 2:
            channel_opts.append(2)

        last_err = None
        for rate in rates:
            for ch in channel_opts:
                stream = None
                try:
                    self.capture_sample_rate = rate
                    stream = sd.InputStream(
                        device=dev_idx,
                        channels=ch,
                        samplerate=rate,
                        blocksize=max(256, int(rate * 0.2)),  # 200ms blocks
                        callback=self._audio_callback
                    )
                    stream.start()
                    return stream, rate, ch
                except Exception as e:
                    last_err = e
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
        raise last_err or RuntimeError(f"Could not open audio device {dev_idx}")

    def _init_hardware_stream(self):
        if not self.is_running:
            return
        try:
            candidates = self._rank_input_candidates(self.device_index)
        except Exception as e:
            print(f"[AudioDetector] ⚠️ Không thể liệt kê thiết bị Micro: {e}")
            candidates = []
        opened = False
        for idx, dev_info in candidates:
            if not self.is_running:
                return
            dev_name = str(dev_info.get("name", f"Device {idx}")).splitlines()[0]
            try:
                stream, rate, ch = self._try_open_stream_on_device(idx, dev_info)
                self.stream = stream
                self.device_index = idx
                self.capture_sample_rate = rate
                self.mic_connected = True
                opened = True
                print(f"[AudioDetector] ✅ Đã kết nối Micro [{idx}] '{dev_name}' ({rate}Hz, {ch}ch -> AI {self.sample_rate}Hz)!")
                break
            except Exception as e:
                print(f"[AudioDetector] ⚠️ Bỏ qua Micro [{idx}] '{dev_name}': {e}")

        if not opened:
            self.stream = None
            self.mic_connected = False
            self.top_sound_label = "Chưa kết nối Micro"
            print("[AudioDetector] ⚠️ Không tìm thấy Micro khả dụng trên hệ thống — tiếp tục chạy ở chế độ chờ (Audio standby).")

    def _startup_and_inference_loop(self):
        self._init_hardware_stream()
        self._inference_loop()

    def start(self):
        if self.is_running:
            return
        self.is_running = True
        self.worker_thread = threading.Thread(target=self._startup_and_inference_loop, daemon=True)
        self.worker_thread.start()
        print("[AudioDetector] Audio detector started (async hardware init).")

    def stop(self):
        self.is_running = False
        if self.stream:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        self.mic_connected = False
        print("[AudioDetector] Audio detector stopped.")

    def switch_device(self, new_device_index: int):
        """Đổi nóng cổng Micro thu âm ngay lập tức (tự tương thích mọi tần số mẫu Windows/Mac)."""
        if new_device_index == self.device_index and self.stream is not None:
            return
        try:
            print(f"[AudioDetector] 🔄 Chuyển cổng Micro sang thiết bị số {new_device_index}...")
            if self.stream:
                try:
                    self.stream.stop()
                    self.stream.close()
                except Exception:
                    pass
                self.stream = None
            idx = int(new_device_index)
            dev_info = sd.query_devices(idx)
            stream, rate, ch = self._try_open_stream_on_device(idx, dev_info)
            self.device_index = idx
            self.stream = stream
            self.capture_sample_rate = rate
            self.mic_connected = True
            print(f"[AudioDetector] ✅ Đã kết nối Micro số {self.device_index} ({rate}Hz, {ch}ch) thành công!")
        except Exception as e:
            self.mic_connected = False
            print(f"[AudioDetector] ⚠️ Lỗi chuyển cổng Micro ({new_device_index}): {e}")

    def get_status(self):
        now_t = time.time()
        whimpers_60s = sum(1 for t in self.whimper_history if (now_t - t) <= 60.0)
        is_sustained = bool(self.continuous_cry_seconds >= self.min_sustained_cry_seconds)
        is_fussing = bool((0.0 < self.continuous_cry_seconds < self.min_sustained_cry_seconds) or ("ọ ẹ" in self.top_sound_label))
        # Quy đổi RMS tương đối sang thang dB phòng ngủ (chuẩn AAP < 50 dB bảo vệ thính giác bé)
        rms = max(1e-5, float(self.current_volume))
        est_db = round(float(np.clip(20.0 * np.log10(rms / 0.005) + 30.0, 28.0, 88.0)), 1)
        self.ambient_db = est_db
        noise_too_loud = est_db > 55.0
        if est_db <= 45.0:
            self.noise_status_vi = "Yên tĩnh lý tưởng (Chuẩn AAP < 50 dB)"
        elif est_db <= 55.0:
            self.noise_status_vi = "Âm thanh phòng bình thường"
        else:
            self.noise_status_vi = f"Hơi ồn ({est_db} dB > chuẩn AAP 50 dB)"
        return {
            "volume": round(self.current_volume * 100, 1),
            "ambient_db": est_db,
            "noise_too_loud": noise_too_loud,
            "noise_status_vi": self.noise_status_vi,
            "cry_probability": round(self.cry_probability * 100, 1),
            "is_crying": is_sustained,
            "is_fussing": is_fussing,
            "continuous_cry_seconds": round(self.continuous_cry_seconds, 1),
            "recent_whimpers_60s": whimpers_60s,
            "cough_probability": round(self.cough_probability * 100, 1),
            "is_coughing": self.cough_probability >= self.cough_threshold,
            "choke_probability": round(getattr(self, "choke_probability", 0.0) * 100, 1),
            "is_choking": getattr(self, "choke_probability", 0.0) >= getattr(self, "choke_threshold", 0.20),
            "top_sound": self.top_sound_label,
            "cry_translation": self.last_cry_translation,
            "acoustic_events": list(self.acoustic_event_log)[-5:],
        }
