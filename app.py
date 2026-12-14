import os
import io
import asyncio
import tempfile
import urllib.parse
import requests
import edge_tts
from functools import lru_cache
from flask import Flask, render_template, request, jsonify, send_file
from deep_translator import MyMemoryTranslator
from gtts import gTTS
from gtts.lang import tts_langs

app = Flask(__name__)

LANGUAGES = {
    'af': 'Afrikaans', 'sq': 'Albanian', 'am': 'Amharic', 'ar': 'Arabic',
    'hy': 'Armenian', 'az': 'Azerbaijani', 'eu': 'Basque', 'be': 'Belarusian',
    'bn': 'Bengali', 'bs': 'Bosnian', 'bg': 'Bulgarian', 'ca': 'Catalan',
    'ceb': 'Cebuano', 'ny': 'Chichewa', 'zh-cn': 'Chinese (Simplified)',
    'zh-tw': 'Chinese (Traditional)', 'co': 'Corsican', 'hr': 'Croatian',
    'cs': 'Czech', 'da': 'Danish', 'nl': 'Dutch', 'en': 'English',
    'eo': 'Esperanto', 'et': 'Estonian', 'tl': 'Filipino', 'fi': 'Finnish',
    'fr': 'French', 'fy': 'Frisian', 'gl': 'Galician', 'ka': 'Georgian',
    'de': 'German', 'el': 'Greek', 'gu': 'Gujarati', 'ht': 'Haitian Creole',
    'ha': 'Hausa', 'haw': 'Hawaiian', 'iw': 'Hebrew', 'hi': 'Hindi',
    'hmn': 'Hmong', 'hu': 'Hungarian', 'is': 'Icelandic', 'ig': 'Igbo',
    'id': 'Indonesian', 'ga': 'Irish', 'it': 'Italian', 'ja': 'Japanese',
    'jw': 'Javanese', 'kn': 'Kannada', 'kk': 'Kazakh', 'km': 'Khmer',
    'rw': 'Kinyarwanda', 'ko': 'Korean', 'ku': 'Kurdish (Kurmanji)',
    'ky': 'Kyrgyz', 'lo': 'Lao', 'la': 'Latin', 'lv': 'Latvian',
    'lt': 'Lithuanian', 'lb': 'Luxembourgish', 'mk': 'Macedonian',
    'mg': 'Malagasy', 'ms': 'Malay', 'ml': 'Malayalam', 'mt': 'Maltese',
    'mi': 'Maori', 'mr': 'Marathi', 'mn': 'Mongolian', 'my': 'Myanmar (Burmese)',
    'ne': 'Nepali', 'no': 'Norwegian', 'or': 'Odia', 'ps': 'Pashto',
    'fa': 'Persian', 'pl': 'Polish', 'pt': 'Portuguese', 'pa': 'Punjabi',
    'ro': 'Romanian', 'ru': 'Russian', 'sm': 'Samoan', 'gd': 'Scots Gaelic',
    'sr': 'Serbian', 'st': 'Sesotho', 'sn': 'Shona', 'sd': 'Sindhi',
    'si': 'Sinhala', 'sk': 'Slovak', 'sl': 'Slovenian', 'so': 'Somali',
    'es': 'Spanish', 'su': 'Sundanese', 'sw': 'Swahili', 'sv': 'Swedish',
    'tg': 'Tajik', 'ta': 'Tamil', 'tt': 'Tatar', 'te': 'Telugu',
    'th': 'Thai', 'tr': 'Turkish', 'tk': 'Turkmen', 'uk': 'Ukrainian',
    'ur': 'Urdu', 'ug': 'Uyghur', 'uz': 'Uzbek', 'vi': 'Vietnamese',
    'cy': 'Welsh', 'xh': 'Xhosa', 'yi': 'Yiddish', 'yo': 'Yoruba', 'zu': 'Zulu'
}

GTTS_LANG_MAP = {
    'zh-cn': 'zh-CN',
    'zh-tw': 'zh-TW',
    'iw': 'he',
    'jw': 'jv',
}

EDGE_VOICE_MAP = {
    'en': 'en-US-AriaNeural',
    'es': 'es-ES-ElviraNeural',
    'fr': 'fr-FR-DeniseNeural',
    'de': 'de-DE-KatjaNeural',
    'hi': 'hi-IN-SwaraNeural',
    'te': 'te-IN-ShrutiNeural',
    'ta': 'ta-IN-PallaviNeural',
    'ja': 'ja-JP-NanamiNeural',
    'ko': 'ko-KR-SunHiNeural',
    'zh-cn': 'zh-CN-XiaoxiaoNeural',
    'zh-CN': 'zh-CN-XiaoxiaoNeural',
    'zh-TW': 'zh-TW-HsiaoChenNeural',
    'ar': 'ar-SA-ZariyahNeural',
    'ru': 'ru-RU-SvetlanaNeural',
    'pt': 'pt-BR-FranciscaNeural',
    'it': 'it-IT-ElsaNeural',
}


async def _generate_edge_tts(text: str, voice: str) -> io.BytesIO:
    communicate = edge_tts.Communicate(text, voice)
    audio_io = io.BytesIO()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            audio_io.write(chunk["data"])
    audio_io.seek(0)
    if audio_io.getbuffer().nbytes == 0:
        raise RuntimeError("Empty audio stream from edge-tts")
    return audio_io


def _generate_offline_tts(text: str) -> io.BytesIO:
    """100% offline Windows SAPI5 audio fallback using pyttsx3."""
    try:
        import pythoncom
        pythoncom.CoInitialize()
    except Exception:
        pass

    import pyttsx3
    engine = pyttsx3.init()
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        temp_path = tmp.name
    try:
        engine.save_to_file(text, temp_path)
        engine.runAndWait()
        engine.stop()
        with open(temp_path, "rb") as f:
            data = f.read()
        if not data:
            raise RuntimeError("Empty audio from pyttsx3")
        return io.BytesIO(data)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def _translate_via_gtx(text: str, src_lang: str, target_lang: str) -> str:
    encoded = urllib.parse.quote(text)
    url = (
        f"https://translate.googleapis.com/translate_a/single"
        f"?client=gtx&sl={src_lang}&tl={target_lang}&dt=t&q={encoded}"
    )
    resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=6)
    resp.raise_for_status()
    payload = resp.json()
    return "".join(chunk[0] for chunk in payload[0] if chunk and chunk[0])


def _translate_via_lingva(text: str, src_lang: str, target_lang: str) -> str:
    encoded = urllib.parse.quote(text)
    url = f"https://lingva.ml/api/v1/{src_lang}/{target_lang}/{encoded}"
    resp = requests.get(url, timeout=6)
    resp.raise_for_status()
    data = resp.json()
    if "translation" in data and data["translation"]:
        return data["translation"]
    raise ValueError("Empty Lingva response")


def _translate_via_mymemory(text: str, src_lang: str, target_lang: str) -> str:
    effective_src = 'en' if src_lang == 'auto' else src_lang
    if effective_src == 'zh-cn':
        effective_src = 'zh-CN'
    if target_lang == 'zh-cn':
        target_lang = 'zh-CN'
    return MyMemoryTranslator(source=effective_src, target=target_lang).translate(text)


@lru_cache(maxsize=1024)
def perform_translation_cached(text: str, src_lang: str, target_lang: str) -> str:
    if src_lang == target_lang and src_lang != 'auto':
        return text

    for provider in (_translate_via_gtx, _translate_via_lingva, _translate_via_mymemory):
        try:
            translated = provider(text, src_lang, target_lang)
            if translated and translated.strip():
                return translated.strip()
        except Exception:
            continue

    raise RuntimeError("All translation providers failed.")


@app.route('/')
def index():
    return render_template('index.html', languages=LANGUAGES)


@app.route('/api/translate', methods=['POST'])
def translate():
    data = request.get_json(silent=True) or {}
    text = data.get('text', '').strip()
    src_lang = data.get('source', 'auto')
    target_lang = data.get('target', 'en')

    if not text:
        return jsonify({'error': 'Text input cannot be empty'}), 400

    try:
        translated_text = perform_translation_cached(text, src_lang, target_lang)
        return jsonify({
            'success': True,
            'translated_text': translated_text,
            'source_lang': src_lang,
            'target_lang': target_lang
        })
    except Exception as e:
        print(f"[Translation Error]: {e}")
        return jsonify({'error': 'Translation service temporarily unavailable.'}), 502


@app.route('/api/tts', methods=['POST'])
def text_to_speech():
    data = request.get_json(silent=True) or {}
    text = (data.get('text') or '').strip()
    target_lang = (data.get('lang') or data.get('target') or 'en').strip().lower()

    if not text:
        return jsonify({'error': 'No text provided for audio generation'}), 400

    mapped_lang = GTTS_LANG_MAP.get(target_lang, target_lang)
    try:
        supported_langs = tts_langs()
    except Exception:
        supported_langs = LANGUAGES
    if mapped_lang not in supported_langs:
        base_lang = mapped_lang.split('-')[0]
        mapped_lang = base_lang if base_lang in supported_langs else 'en'

    # 1. Primary: edge-tts neural MP3 (no Google rate limits)
    try:
        voice = EDGE_VOICE_MAP.get(mapped_lang, 'en-US-AriaNeural')
        audio_io = asyncio.run(_generate_edge_tts(text, voice))
        return send_file(
            audio_io,
            mimetype='audio/mpeg',
            as_attachment=False,
            download_name='translation.mp3'
        )
    except Exception as e:
        print(f"[Edge-TTS Error]: {type(e).__name__}: {e}")

    # 2. Secondary: gTTS MP3
    try:
        tts = gTTS(text=text, lang=mapped_lang, slow=False)
        audio_io = io.BytesIO()
        tts.write_to_fp(audio_io)
        audio_io.seek(0)
        return send_file(
            audio_io,
            mimetype='audio/mpeg',
            as_attachment=False,
            download_name='translation.mp3'
        )
    except Exception as e:
        print(f"[gTTS Error]: {type(e).__name__}: {e}")

    # 3. Tertiary: 100% offline local WAV fallback
    try:
        audio_io = _generate_offline_tts(text)
        return send_file(
            audio_io,
            mimetype='audio/wav',
            as_attachment=False,
            download_name='translation.wav'
        )
    except Exception as e:
        print(f"[Offline TTS Error]: {type(e).__name__}: {e}")

    return jsonify({'error': 'All TTS engines failed.'}), 502


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    debug_mode = os.environ.get('FLASK_DEBUG', 'False').lower() == 'true'
    app.run(host='0.0.0.0', port=port, debug=debug_mode)