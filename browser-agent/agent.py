"""
Agente de navegador de Multiagent Core.

Corre en la PC del usuario con un Chrome propio (perfil separado) donde el usuario inició
sesión una vez en ChatGPT, Gemini, Grok, Meta AI, Hark y Gemini Notebook. Toma pedidos de la
cola del servidor, los escribe en el sitio, espera la respuesta y la devuelve (texto e imágenes).

Uso:
  python agent.py login          abre el Chrome del agente para iniciar sesión en cada servicio
  python agent.py pair CODIGO    vincula esta PC (el código lo genera browser_pair)
  python agent.py run            atiende pedidos (lo arranca solo el inicio de Windows)
"""
import asyncio
import base64
import hashlib
import json
import re
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

SERVER = os.environ.get("MAC_SERVER", "https://multiagent-core-mcp.ernesto-s-galloni.workers.dev")
HOME = Path(os.environ.get("MAC_HOME", Path.home() / ".multiagent-browser"))
PROFILE = HOME / "profile"
CONFIG = HOME / "config.json"
POLL_SECONDS = 5
# Subir este número con cada cambio del agente (y LATEST_AGENT_VERSION en el servidor).
AGENT_VERSION = 16
STATE_EVERY = 6 * 60 * 60
MAX_WAIT_SECONDS = 300

# Selectores por servicio. Si un sitio cambia, se edita acá (o en services.json junto al agente).
SERVICES = {
    "chatgpt": {
        "url": "https://chatgpt.com/",
        "input": ["div.ProseMirror[contenteditable='true']", "[aria-label*='Preguntar a ChatGPT']", "#prompt-textarea", "div[contenteditable='true']", "textarea"],
        "response": ["[data-markdown-text-style='assistant-message']", "[data-chatgpt-assistant-response]",
                     "[data-response-body]", "[data-message-author-role='assistant']"],
        "strict": True,
        "busy": ["[data-talvt-turn-state]:not([data-talvt-turn-state='complete'])",
                 "button[data-testid='stop-button']", "button[aria-label*='Stop']", "button[aria-label*='Detener']"],
    },
    "gemini": {
        "url": "https://gemini.google.com/app",
        "input": ["rich-textarea div[contenteditable='true']", "div.ql-editor[contenteditable='true']",
                  "[contenteditable='true'][aria-label*='Preguntarle']", "[role='textbox'][contenteditable='true']",
                  "div[contenteditable='true']", "textarea"],
        "response": ["model-response", "message-content"],
        "busy": ["button[aria-label*='Stop']", "button[aria-label*='Detener']"],
    },
    "grok": {
        "url": "https://grok.com/",
        "input": ["textarea", "div[contenteditable='true']"],
        "response": ["[data-testid='assistant-message']", "[data-testid*='assistant']",
                     "[role='article'][data-message-bubble]:not([data-testid='user-message'])",
                     "[class*='response-content']"],
        "busy": ["button[aria-label*='Stop']", "button[aria-label*='Detener']"],
    },
    "meta": {
        "url": "https://www.meta.ai/",
        "input": ["textarea", "div[contenteditable='true']"],
        "response": ["[data-testid*='message']", "[role='article']"],
        "busy": ["[aria-label*='Stop']", "[aria-label*='Detener']"],
    },
    "hark": {
        "url": "https://hark.com/",
        "input": ["textarea", "div[contenteditable='true']"],
        "response": ["[data-role='assistant']", "[class*='assistant']"],
        "busy": ["[aria-label*='Stop']", "[aria-label*='Detener']"],
    },
    "colab": {"url": "https://colab.research.google.com/", "input": [], "response": [], "busy": []},
    "claude": {
        "url": "https://claude.ai/new",
        "input": ["div.ProseMirror[contenteditable='true']", "[aria-label*='Claude'][contenteditable='true']",
                  "div[contenteditable='true']"],
        "response": ["div[data-is-streaming='false'] .font-claude-response", ".font-claude-response",
                     ".font-claude-message", "[data-testid='assistant-message']"],
        "busy": ["[data-is-streaming='true']", "button[aria-label*='Detener']", "button[aria-label*='Stop']"],
        "strict": True,
        # Organizar chats y proyectos de claude.ai (el servidor puede corregir estas direcciones).
        "admin": {
            "home": "https://claude.ai/recents",
            "orgs": "/api/organizations",
            "chats": "/api/organizations/{org}/chat_conversations?limit=1000",
            "chat": "/api/organizations/{org}/chat_conversations/{chat}",
            "projects": "/api/organizations/{org}/projects?limit=500",
            "createProject": [{"method": "POST", "path": "/api/organizations/{org}/projects",
                               "body": {"name": "{name}", "description": "{description}", "is_private": True}}],
            "move": [{"method": "POST", "path": "/api/organizations/{org}/chat_conversations/move_many",
                      "body": {"conversation_uuids": ["{chat}"], "project_uuid": "{project}"}},
                     {"method": "PUT", "path": "/api/organizations/{org}/chat_conversations/{chat}",
                      "body": {"project_uuid": "{project}"}}],
            "rename": [{"method": "PUT", "path": "/api/organizations/{org}/chat_conversations/{chat}",
                        "body": {"name": "{name}"}}],
        },
    },
    "notebook": {
        "url": "https://notebook.google.com/",
        "input": ["textarea", "div[contenteditable='true']"],
        "response": [".to-user-container", "[class*='response']"],
        "busy": ["[aria-label*='Stop']", "[aria-label*='Detener']"],
    },
}
COLAB_URL = "https://colab.research.google.com/github/ernestosgalloni-hash/multiagent-compute/blob/main/notebooks/voz.ipynb"
COLAB_MAX_SECONDS = 40 * 60

_extra = Path(__file__).with_name("services.json")
if _extra.exists():
    for name, conf in json.loads(_extra.read_text(encoding="utf-8")).items():
        SERVICES.setdefault(name, {}).update(conf)


def http(path, body=None, token=None):
    """Solo para 'pair' (fuera del bucle). Usa la red de Playwright si urllib falla por certificados."""
    request = urllib.request.Request(
        SERVER + path,
        data=json.dumps(body or {}).encode(),
        headers={"content-type": "application/json", **({"authorization": "Bearer " + token} if token else {})},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())


CONFIG_KEYS = {"url": str, "input": list, "response": list, "busy": list, "strict": bool, "modelPicker": list,
               "noise": list, "fullSize": list, "images": list, "errorText": list, "downloadButton": list,
               "imageContainer": list, "admin": dict,
               "moreButton": list, "downloadMenuItem": list}


def apply_site_config(config):
    """Aplica selectores servidos por el servidor (solo datos: direcciones y selectores, nunca código)."""
    for name, conf in (config or {}).items():
        if not isinstance(conf, dict) or not re.fullmatch(r"[a-z0-9-]{2,30}", name):
            continue
        if name not in SERVICES:
            if not (isinstance(conf.get("url"), str) and conf["url"].startswith("https://")):
                continue
            SERVICES[name] = {"url": conf["url"], "input": [], "response": [], "busy": []}
        for key, kind in CONFIG_KEYS.items():
            value = conf.get(key)
            if isinstance(value, kind) and (kind is not list or all(isinstance(v, str) for v in value)):
                SERVICES[name][key] = value


async def api_post(api, path, body, token):
    # La red de Playwright trae sus propios certificados: evita errores SSL de Python en Windows.
    # Reintenta si Cloudflare responde 5xx o se corta la red (ráfagas de muchos pedidos).
    for attempt in range(5):
        try:
            response = await api.post(SERVER + path, data=body,
                                      headers={"authorization": "Bearer " + token}, timeout=60000)
        except Exception:
            if attempt == 4:
                raise
            await asyncio.sleep(5 * (attempt + 1))
            continue
        if response.status >= 500 and attempt < 4:
            await asyncio.sleep(5 * (attempt + 1))
            continue
        if not response.ok:
            raise RuntimeError("HTTP " + str(response.status) + ": " + (await response.text())[:200])
        return await response.json()


async def upload_files(api, job_id, files, headers):
    """Sube cada imagen sola y en binario (el servidor la pasa a Drive sin leerla entera).
    Devuelve las que no se pudieron subir, para mandarlas por el camino viejo."""
    left = []
    for n, f in enumerate(files or [], start=1):
        if not f.get("base64"):
            left.append(f)
            continue
        body = base64.b64decode(f["base64"])
        url = SERVER + "/browser/upload?job=" + job_id + "&n=" + str(n) + "&mime=" + urllib.parse.quote(f["mime"])
        sent = False
        for attempt in range(4):
            try:
                response = await api.post(url, data=body, headers={**headers, "content-type": f["mime"]},
                                          timeout=180000)
                if response.ok:
                    sent = True
                    break
                if response.status < 500:
                    break
            except Exception:
                pass
            await asyncio.sleep(5 * (attempt + 1))
        if not sent:
            left.append(f)
    return left


def load_token():
    if not CONFIG.exists():
        sys.exit("Esta PC no está vinculada. Ejecutá: python agent.py pair CODIGO")
    return json.loads(CONFIG.read_text())["token"]


async def open_browser(playwright, visible):
    PROFILE.mkdir(parents=True, exist_ok=True)
    args = ["--disable-blink-features=AutomationControlled"]
    if not visible:
        args.append("--window-position=-2400,-2400")  # fuera de la pantalla: no molesta
    kwargs = dict(user_data_dir=str(PROFILE), headless=False, args=args, accept_downloads=True,
                  ignore_default_args=["--enable-automation"], viewport={"width": 1280, "height": 900})
    try:
        return await playwright.chromium.launch_persistent_context(channel="chrome", **kwargs)
    except Exception:
        return await playwright.chromium.launch_persistent_context(**kwargs)


async def first(page, selectors, timeout=15000):
    """Primer elemento VISIBLE (de atrás para adelante) que coincida con algún selector."""
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        for selector in selectors:
            try:
                matches = page.locator(selector)
                for i in range(await matches.count() - 1, -1, -1):
                    element = matches.nth(i)
                    if await element.is_visible():
                        return element
            except Exception:
                pass
        await asyncio.sleep(0.5)
    return None


async def busy(page, selectors):
    for selector in selectors:
        try:
            if await page.locator(selector).count():
                return True
        except Exception:
            pass
    return False


async def text_after_prompt(page, prompt):
    body = await page.evaluate("""() => {
        const clone = document.body.cloneNode(true);
        clone.querySelectorAll('script, style, noscript, template, svg, iframe, textarea, [contenteditable="true"], ' +
                               'button, nav, header, footer, aside, [role="navigation"], [aria-hidden="true"]')
             .forEach((e) => e.remove());
        return clone.innerText;
    }""")
    anchor = prompt.strip()[:60]
    index = body.rfind(anchor) if anchor else -1
    return (body[index + len(prompt.strip()):] if index >= 0 else "").strip()[:20000]


async def selector_text(page, conf):
    for selector in conf["response"]:
        try:
            matches = page.locator(selector)
            for i in range(await matches.count() - 1, -1, -1):
                element = matches.nth(i)
                text = (await element.inner_text()).strip()
                if text:
                    return element, text
        except Exception:
            pass
    return None, ""


async def last_response(page, conf, prompt, before=""):
    element, text = await selector_text(page, conf)
    if not text or text == before:
        # Sin bloque de respuesta propio (o es una etiqueta que ya estaba): lo que apareció tras el pedido.
        return None, await text_after_prompt(page, prompt)
    return element, text


COPY_BUTTONS = "button[aria-label*='Copy'], button[aria-label*='Copiar'], button[data-testid*='copy']"


async def copy_count(page):
    try:
        return await page.locator(COPY_BUTTONS).count()
    except Exception:
        return 0


UI_NOISE = re.compile(
    r"puede cometer errores|can make mistakes|terminó de responder|finished responding|"
    r"arrastrable|draggable|^(Fast|Pensar|Instantáneo|Automático|Chat|Tarea|Hoy|Copiar|Compartir|Thoughts|"
    r"expand_more|expand_less|more_horiz|more_vert|content_copy|thumb_up|thumb_down|keep_pin|share)$",
    re.IGNORECASE,
)


LIMIT_TEXT = re.compile(r"límite de uso|limite de uso|usage limit|rate limit|alcanzaste el límite|"
                        r"you've reached|has alcanzado el límite|try again later|inténtalo de nuevo más tarde",
                        re.IGNORECASE)


async def error_text(page, conf):
    """Texto de negativa, cuota o sesión cerrada que muestre el sitio (patrones en la configuración)."""
    patterns = (conf or {}).get("errorText") or []
    if not patterns:
        return ""
    try:
        body = await page.inner_text("body")
    except Exception:
        return ""
    for pattern in patterns:
        match = re.search(pattern, body, re.IGNORECASE)
        if match:
            start = max(0, match.start() - 150)
            return body[start:match.end() + 250].strip()
    return ""


def clean(text, conf=None):
    extra = [re.compile(p, re.IGNORECASE) for p in (conf or {}).get("noise", []) if isinstance(p, str)]
    lines = [line for line in text.splitlines()
             if not UI_NOISE.search(line.strip()) and not any(rx.search(line.strip()) for rx in extra)]
    return "\n".join(lines).strip()


LAST_IMAGE_PROBLEMS = []
LOW_RES_PREVIEWS = []  # capturas de baja resolución, solo para diagnóstico


def full_size_url(url, conf):
    """Reescribe la URL de una vista previa a la original (reglas en la configuración del servidor)."""
    for rule in (conf or {}).get("fullSize", []):
        if isinstance(rule, list) and len(rule) == 2:
            url = re.sub(rule[0], rule[1], url)
    return url


async def media_sources(page, element, conf):
    root = element if element is not None else page
    selectors = (conf or {}).get("images") or ["img", "video", "video source"]
    found = []
    for selector in selectors:
        try:
            found += await root.locator(selector).evaluate_all("""(els) => els.map((e) => ({
                src: e.currentSrc || e.src || '', video: e.tagName !== 'IMG',
                w: e.naturalWidth || e.videoWidth || 0, h: e.naturalHeight || e.videoHeight || 0 }))""")
        except Exception:
            pass
    seen, out = set(), []
    for item in found:
        if item["src"] and item["src"] not in seen and (item["video"] or max(item["w"], item["h"]) >= 200):
            seen.add(item["src"])
            out.append(item)
    return out


DOWNLOAD_RE = re.compile(r"descargar|download", re.IGNORECASE)
FULL_SIZE_RE = re.compile(r"tama[nñ]o completo|full.?size|original|alta resoluci[oó]n|high.?res", re.IGNORECASE)
MIN_FULL_SIDE = 1000  # una vista previa (p. ej. 286x512) no sirve: se pide la imagen original


async def image_containers(root, conf, limit):
    """Una entrada por imagen (sin repetir la misma con varios selectores): (locator, src, ancho, alto)."""
    out, seen = [], set()
    for selector in (conf or {}).get("imageContainer") or ["img"]:
        try:
            matches = root.locator(selector)
            for i in range(await matches.count()):
                loc = matches.nth(i)
                info = await loc.evaluate("""(e) => { const i = e.tagName === 'IMG' ? e : e.querySelector('img');
                    return i ? {src: i.currentSrc || i.src || '', w: i.naturalWidth || 0, h: i.naturalHeight || 0}
                             : {src: '', w: 0, h: 0}; }""")
                if not info["src"] or info["src"] in seen or max(info["w"], info["h"]) < 200:
                    continue
                seen.add(info["src"])
                out.append((loc, info["src"], info["w"], info["h"]))
        except Exception:
            pass
    return out[:limit]


async def labels_near(locator, levels=6):
    """Textos/aria-label de los botones cercanos a la imagen (para el diagnóstico)."""
    try:
        return await locator.locator(f"xpath=ancestor-or-self::*[{levels}]").first.locator(
            "button, [role=button], [role=menuitem]").evaluate_all(
            """(els) => [...new Set(els.map((e) => (e.getAttribute('aria-label') || e.getAttribute('data-test-id') ||
                e.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 40)).filter(Boolean))].slice(0, 12)""")
    except Exception:
        return []


async def nearest(locator, selectors, levels=8):
    """Busca el primer botón que coincida subiendo por los ancestros de la imagen (no solo el más cercano)."""
    for level in range(1, levels + 1):
        scope = locator.locator(f"xpath=ancestor-or-self::*[{level}]").first
        for selector in selectors:
            try:
                candidate = scope.locator(selector)
                if await candidate.count():
                    return candidate.first
            except Exception:
                pass
    return None


async def page_menu_download(page, conf):
    """Opción "Descargar" de un menú abierto (los menús se dibujan fuera de la respuesta, en toda la página)."""
    for selector in (conf or {}).get("downloadMenuItem") or []:
        candidate = page.locator(selector)
        if await candidate.count():
            return candidate.first
    for role in ("menuitem", "button"):
        candidate = page.get_by_role(role, name=DOWNLOAD_RE)
        if await candidate.count():
            return candidate.last
    return None


async def click_for_download(page, target, timeout=30000):
    """Hace clic y espera el archivo; si aparece un submenú de tamaños, elige el tamaño completo."""
    try:
        async with page.expect_download(timeout=timeout) as info:
            await target.click(timeout=5000)
            await asyncio.sleep(1.5)
            sizes = page.get_by_role("menuitem", name=FULL_SIZE_RE)
            if await sizes.count():
                await sizes.first.click(timeout=5000)
        return await info.value
    except Exception:
        return None


async def read_download(download):
    data = Path(await download.path()).read_bytes()
    name = (download.suggested_filename or "").lower()
    mime = "image/jpeg" if name.endswith((".jpg", ".jpeg")) else "image/webp" if name.endswith(".webp") \
        else "video/mp4" if name.endswith(".mp4") else "image/png"
    return {"mime": mime, "base64": base64.b64encode(data).decode()} if 0 < len(data) <= 20_000_000 else None


async def download_one(page, loc, conf):
    """Prueba, en orden: botón Descargar cerca de la imagen, menú "…" de la imagen, visor ampliado."""
    await loc.scroll_into_view_if_needed(timeout=5000)
    await loc.hover(timeout=5000)
    await asyncio.sleep(0.8)
    tried = []
    button = await nearest(loc, (conf or {}).get("downloadButton") or [])
    if button is not None:
        download = await click_for_download(page, button)
        if download:
            return await read_download(download), "botón"
        tried.append("botón cercano sin archivo")
    more = await nearest(loc, (conf or {}).get("moreButton") or [])
    if more is not None:
        try:
            await more.click(timeout=5000)
            await asyncio.sleep(1)
            item = await page_menu_download(page, conf)
            if item is not None:
                download = await click_for_download(page, item)
                if download:
                    return await read_download(download), "menú"
                tried.append("menú: opción Descargar sin archivo")
            else:
                tried.append("menú abierto sin opción Descargar")
        except Exception as error:
            tried.append("menú: " + str(error).splitlines()[0][:60])
        await page.keyboard.press("Escape")
    try:  # visor ampliado: clic en la imagen y buscar Descargar en toda la página
        await loc.click(timeout=5000)
        await asyncio.sleep(1.5)
        target = await page_menu_download(page, conf)
        if target is None:
            for selector in (conf or {}).get("downloadButton") or []:
                candidate = page.locator(selector)
                if await candidate.count():
                    target = candidate.last
                    break
        if target is not None:
            download = await click_for_download(page, target)
            await page.keyboard.press("Escape")
            if download:
                return await read_download(download), "visor"
            tried.append("visor: Descargar sin archivo")
        else:
            tried.append("visor sin Descargar")
            await page.keyboard.press("Escape")
    except Exception as error:
        tried.append("visor: " + str(error).splitlines()[0][:60])
    return None, "; ".join(tried) or "sin botón ni menú de descarga"


async def canvas_copy(page, src):
    """Plan C: copia la imagen ya cargada a un canvas en su tamaño natural."""
    return await page.evaluate("""(src) => { const img = [...document.images].find((i) => (i.currentSrc || i.src) === src);
        if (!img) throw new Error('imagen no encontrada');
        const c = document.createElement('canvas'); c.width = img.naturalWidth; c.height = img.naturalHeight;
        c.getContext('2d').drawImage(img, 0, 0);
        return {data: c.toDataURL('image/png'), w: c.width, h: c.height}; }""", src)


async def _collect_images(page, element, conf=None, limit=8):
    root = element if element is not None else page
    files, problems = [], []
    LOW_RES_PREVIEWS[:] = []
    for loc, src, w, h in await image_containers(root, conf, limit):
        scheme = src.split(":", 1)[0] if ":" in src[:8] else "?"
        detail = f"[{scheme}, {w}x{h}, botones: {', '.join(await labels_near(loc)) or 'ninguno'}]"
        got, how = None, ""
        if (conf or {}).get("downloadButton") or (conf or {}).get("moreButton"):
            try:
                got, how = await download_one(page, loc, conf)
            except Exception as error:
                how = "descarga: " + str(error).splitlines()[0][:80]
        if got:
            files.append(got)
            continue
        reasons = [how]
        try:  # plan B: pedir el archivo por la red (http) o desde la página (blob:/data:)
            if src.startswith("http"):
                response = await page.context.request.get(full_size_url(src, conf), timeout=60000)
                if not response.ok and full_size_url(src, conf) != src:
                    response = await page.context.request.get(src, timeout=60000)
                if response.ok:
                    files.append({"mime": response.headers.get("content-type", "").split(";")[0] or "image/png",
                                  "base64": base64.b64encode(await response.body()).decode()})
                    continue
                reasons.append(f"red: HTTP {response.status}")
            else:
                data = await page.evaluate("""async (src) => { const b = await (await fetch(src)).blob();
                    return await new Promise((ok) => { const r = new FileReader(); r.onload = () => ok(r.result);
                    r.readAsDataURL(b); }); }""", src)
                head, b64 = str(data).split(",", 1)
                files.append({"mime": head[5:head.index(";")] or "image/png", "base64": b64})
                continue
        except Exception as error:
            reasons.append("red: " + str(error).splitlines()[0][:80])
        try:  # plan C: canvas en tamaño natural (solo vale si no es una vista previa)
            copy = await canvas_copy(page, src)
            if max(copy["w"], copy["h"]) >= MIN_FULL_SIDE:
                files.append({"mime": "image/png", "base64": copy["data"].split(",", 1)[1]})
                continue
            reasons.append(f"canvas: solo vista previa {copy['w']}x{copy['h']}")
        except Exception as error:
            reasons.append("canvas: " + str(error).splitlines()[0][:80])
        try:  # último recurso: captura del elemento, solo para diagnóstico (no se da por buena)
            shot = await loc.screenshot(timeout=10000)
            LOW_RES_PREVIEWS.append({"mime": "image/png", "base64": base64.b64encode(shot).decode()})
        except Exception:
            pass
        problems.append(" / ".join(r for r in reasons if r) + " " + detail)
    LAST_IMAGE_PROBLEMS[:] = problems
    return files


SEND_BUTTONS = ["button[data-testid='send-button']", "button[aria-label*='Enviar']", "button[aria-label*='Send']",
                "button[aria-label*='enviar']", "button[type='submit']"]


async def box_text(box):
    try:
        return (await box.input_value()) if await box.evaluate("e => 'value' in e") else (await box.inner_text())
    except Exception:
        return ""


async def send_prompt(page, box, prompt):
    """Escribe con eventos reales (para que la app registre el texto) y confirma que se envió."""
    try:
        await box.click(timeout=5000)
    except Exception:
        try:
            await box.click(timeout=3000, force=True)
        except Exception:
            await box.focus()
    try:
        await box.fill(prompt, timeout=5000)
    except Exception:
        await page.keyboard.insert_text(prompt)
    if not (await box_text(box)).strip():
        await page.keyboard.type(prompt[:2000], delay=5)
    await asyncio.sleep(0.5)
    await page.keyboard.press("Enter")
    await asyncio.sleep(2)
    if prompt.strip()[:40] in await box_text(box):
        # Enter no envió: uso el botón de enviar.
        button = await first(page, SEND_BUTTONS, timeout=3000)
        if button:
            await button.click()
            await asyncio.sleep(2)
    if prompt.strip()[:40] in await box_text(box):
        raise JobError("Escribí el pedido pero el sitio no lo envió.", await screenshot(page))


class JobError(RuntimeError):
    """Error con una captura de pantalla adjunta, para ver qué mostraba el sitio."""
    def __init__(self, message, files):
        super().__init__(message)
        self.files = files


async def screenshot(page):
    try:
        return [{"mime": "image/jpeg", "base64": base64.b64encode(await page.screenshot(type="jpeg", quality=50)).decode()}]
    except Exception:
        return []


async def run_colab(context, job):
    """Voz: abre el cuaderno de Colab con la cuenta de Google del agente, pone el ticket y lo ejecuta."""
    ticket = (job.get("options") or {}).get("ticket", "")
    page = await context.new_page()
    try:
        await page.goto(COLAB_URL, wait_until="domcontentloaded", timeout=90000)
        await asyncio.sleep(8)
        editor = page.locator(".cell.code .monaco-editor, .cell.code .CodeMirror").first
        await editor.wait_for(timeout=60000)
        await editor.click()
        await page.keyboard.press("Control+A")
        await page.keyboard.type('TICKET = "' + ticket + '"', delay=5)
        await page.keyboard.press("Control+F9")  # ejecutar todo
        start = time.time()
        while time.time() - start < COLAB_MAX_SECONDS:
            await asyncio.sleep(10)
            for label in ("Ejecutar de todos modos", "Run anyway"):
                try:
                    button = page.get_by_text(label, exact=True)
                    if await button.count() and await button.first.is_visible():
                        await button.first.click(timeout=3000)
                except Exception:
                    pass
            page_text = await page.inner_text("body")
            for blocker in ("Demasiadas sesiones", "Too many sessions", "No se puede conectar a un backend de GPU",
                            "Cannot connect to GPU backend", "límites de uso de Colab", "usage limits in Colab"):
                if blocker in page_text:
                    raise JobError("Colab no disponible: " + blocker, await screenshot(page))
            # Solo las salidas de las celdas: el código del cuaderno también contiene estas palabras.
            body = "\n".join(await page.locator(".output").all_inner_texts())
            if "MAC_DONE" in body:
                return {"result": "Voz generada en Colab.", "files": []}
            if "MAC_ERROR" in body:
                raise JobError("Colab falló generando la voz.", await screenshot(page))
        raise JobError("Colab tardó demasiado.", await screenshot(page))
    finally:
        await page.close()


THREAD_PAGES = {}
DRIVE_ROOT_NAME = "Multiagent Core"


def drive_root():
    """Carpeta "Multiagent Core" dentro de Google Drive para escritorio (G:\\Mi unidad, etc.)."""
    for letter in "GHIJKLMNOPQRSTUVWXYZDEF":
        for name in ("Mi unidad", "My Drive"):
            base = Path(letter + ":\\") / name
            if base.is_dir():
                root = base / DRIVE_ROOT_NAME
                root.mkdir(exist_ok=True)
                return root
    return None


def safe_name(text, limit=50):
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE).strip().lower()
    return re.sub(r"[\s_-]+", "-", text)[:limit].strip("-") or "archivo"


def save_to_drive(job, files):
    """Guarda las imágenes en Drive (carpeta del proyecto) y devuelve solo sus rutas, sin subir los bytes."""
    options = job.get("options") or {}
    if not options.get("saveLocal"):
        return None  # el servidor sube a Drive (o no hay carpeta de proyecto)
    root = drive_root()
    if root is None or not files:
        return None
    folder = root / safe_name(options.get("folder") or "general", 40)
    folder.mkdir(parents=True, exist_ok=True)
    stem = time.strftime("%Y%m%d-%H%M%S") + "-" + safe_name(job["prompt"], 40)
    saved = []
    for i, f in enumerate(files, 1):
        ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif",
               "video/mp4": "mp4"}.get(f["mime"], f["mime"].split("/")[-1][:5])
        path = folder / f"{stem}-{i}.{ext}"
        path.write_bytes(base64.b64decode(f["base64"]))
        saved.append({"mime": f["mime"], "drivePath": str(path.relative_to(root.parent)).replace("\\", "/")})
    with open(folder / "indice.jsonl", "a", encoding="utf-8") as index:
        index.write(json.dumps({"jobId": job["id"], "prompt": job["prompt"],
                                "files": [x["drivePath"] for x in saved]}, ensure_ascii=False) + "\n")
    return saved


ADMIN_FETCH = """async ({method, path, body}) => {
  const r = await fetch(path, {method, credentials: 'include',
    headers: body ? {'content-type': 'application/json'} : {}, body: body ? JSON.stringify(body) : undefined});
  const t = await r.text();
  let data; try { data = JSON.parse(t); } catch (e) { data = t.slice(0, 300); }
  return {status: r.status, data};
}"""
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def fill_template(value, values):
    if isinstance(value, str):
        for key, text in values.items():
            value = value.replace("{" + key + "}", str(text))
        return value
    if isinstance(value, list):
        return [fill_template(v, values) for v in value]
    if isinstance(value, dict):
        return {k: fill_template(v, values) for k, v in value.items()}
    return value


async def collect_images(page, element, conf=None, limit=8):
    """Igual que _collect_images pero sin repetidas (un mismo archivo bajado dos veces)."""
    seen, unique = set(), []
    for f in await _collect_images(page, element, conf, limit):
        key = hashlib.sha256(f["base64"].encode()).hexdigest()
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


async def run_claude_admin(context, job):
    """Lista u organiza chats y proyectos de claude.ai con la sesión del usuario. Nunca borra nada."""
    admin = SERVICES["claude"].get("admin") or {}
    request = (job.get("options") or {}).get("claudeAdmin") or {}
    page = await context.new_page()
    try:
        await page.goto(admin.get("home", "https://claude.ai/recents"), wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(3)

        async def call(method, path, body=None):
            if not path.startswith("/api/") or method not in ("GET", "POST", "PUT", "PATCH"):
                raise JobError("Operación no permitida: " + method + " " + path, [])
            return await page.evaluate(ADMIN_FETCH, {"method": method, "path": path, "body": body})

        orgs = await call("GET", admin["orgs"])
        if orgs["status"] != 200 or not isinstance(orgs["data"], list) or not orgs["data"]:
            raise JobError("No pude leer la cuenta de claude.ai. ¿La sesión sigue iniciada?", await screenshot(page))
        chosen = next((o for o in orgs["data"] if "chat" in (o.get("capabilities") or [])), orgs["data"][0])
        org = chosen["uuid"]

        async def get_list(key):
            answer = await call("GET", fill_template(admin[key], {"org": org}))
            if answer["status"] != 200:
                raise JobError(f"claude.ai respondió {answer['status']} al leer {key}.", [])
            data = answer["data"]
            return data if isinstance(data, list) else (data.get("data") or data.get("items") or [])

        projects = await get_list("projects")
        by_name = {(p.get("name") or "").strip().lower(): p["uuid"] for p in projects if p.get("uuid")}

        if request.get("action") == "list":
            chats = await get_list("chats")
            names = {p["uuid"]: p.get("name") for p in projects if p.get("uuid")}
            chats.sort(key=lambda c: c.get("updated_at") or "", reverse=True)
            offset, limit = int(request.get("offset") or 0), int(request.get("limit") or 300)
            return {"result": json.dumps({
                "projects": [{"id": p["uuid"], "name": p.get("name")} for p in projects if p.get("uuid")],
                "totalChats": len(chats), "offset": offset,
                "chatColumns": ["id", "title", "project", "updated"],
                "chats": [[c.get("uuid"), (c.get("name") or "(sin título)")[:70],
                           names.get(c.get("project_uuid")) or c.get("project_uuid"),
                           (c.get("updated_at") or "")[:10]] for c in chats[offset:offset + limit]],
            }, ensure_ascii=False), "files": []}

        async def try_candidates(key, values):
            last = None
            for candidate in admin.get(key) or []:
                answer = await call(candidate["method"], fill_template(candidate["path"], values),
                                    fill_template(candidate.get("body"), values))
                if 200 <= answer["status"] < 300:
                    return True, answer["data"]
                last = f"{answer['status']} {str(answer['data'])[:150]}"
            return False, last

        report = []
        for change in (request.get("changes") or [])[:200]:
            op = change.get("op")
            try:
                if op == "create_project":
                    name = change["name"].strip()
                    if name.lower() in by_name:
                        report.append({"op": op, "name": name, "ok": True, "note": "ya existía"})
                        continue
                    ok, data = await try_candidates("createProject",
                                                    {"org": org, "name": name, "description": change.get("description", "")})
                    if ok and isinstance(data, dict) and data.get("uuid"):
                        by_name[name.lower()] = data["uuid"]
                    report.append({"op": op, "name": name, "ok": ok, **({} if ok else {"error": data})})
                elif op == "move":
                    project = change["project"].strip()
                    project_id = project if UUID_RE.match(project) else by_name.get(project.lower())
                    if not project_id:
                        report.append({"op": op, "chat": change.get("chat"), "ok": False,
                                       "error": "No existe el proyecto " + project})
                        continue
                    ok, data = await try_candidates("move", {"org": org, "chat": change["chat"], "project": project_id})
                    if ok and admin.get("chat"):
                        check = await call("GET", fill_template(admin["chat"], {"org": org, "chat": change["chat"]}))
                        if isinstance(check["data"], dict) and "project_uuid" in check["data"]:
                            ok = check["data"]["project_uuid"] == project_id
                            data = None if ok else "el chat no quedó en el proyecto"
                    report.append({"op": op, "chat": change["chat"], "project": project, "ok": ok,
                                   **({} if ok else {"error": data})})
                elif op == "rename":
                    ok, data = await try_candidates("rename", {"org": org, "chat": change["chat"],
                                                               "name": change["name"].strip()})
                    report.append({"op": op, "chat": change["chat"], "name": change["name"], "ok": ok,
                                   **({} if ok else {"error": data})})
                else:
                    report.append({"op": op, "ok": False, "error": "operación desconocida"})
            except JobError:
                raise
            except Exception as error:
                report.append({"op": op, "ok": False, "error": str(error)[:200]})
        return {"result": json.dumps({"changes": report}, ensure_ascii=False), "files": []}
    finally:
        await page.close()


async def run_job(context, job):
    if job["service"] == "colab":
        return await run_colab(context, job)
    if job["service"] == "claude" and (job.get("options") or {}).get("claudeAdmin"):
        return await run_claude_admin(context, job)
    conf = SERVICES[job["service"]]
    options = job.get("options") or {}
    thread = options.get("thread")
    # Lotes: los pedidos del mismo hilo siguen en el mismo chat (una sola pestaña).
    for key in [k for k in THREAD_PAGES if k != thread]:
        try:
            await THREAD_PAGES.pop(key).close()
        except Exception:
            pass
    reuse = bool(thread) and thread in THREAD_PAGES and not THREAD_PAGES[thread].is_closed()
    page = THREAD_PAGES[thread] if reuse else await context.new_page()
    if thread:
        THREAD_PAGES[thread] = page
    try:
        if not reuse:
            target = options.get("chatUrl") or options.get("notebookUrl") or conf["url"]
            await page.goto(target, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(2)
        if options.get("model") and conf.get("modelPicker"):
            # Elige el modelo (p. ej. Haiku o Sonnet en claude.ai) antes de escribir.
            try:
                picker = await first(page, conf["modelPicker"], timeout=10000)
                if picker:
                    await picker.click(timeout=5000)
                    await asyncio.sleep(1)
                    choice = page.get_by_role("menuitem", name=re.compile(options["model"], re.IGNORECASE))
                    if not await choice.count():
                        choice = page.get_by_text(re.compile(options["model"], re.IGNORECASE))
                    await choice.first.click(timeout=5000)
                    await asyncio.sleep(1)
            except Exception as error:
                print("No pude elegir el modelo:", error)
        if "accounts.google.com" in page.url:
            account = page.locator("[data-identifier], [data-email]").first
            if await account.count():
                await account.click()
                await page.wait_for_load_state("domcontentloaded")
                await asyncio.sleep(4)
        for label in ("Rechazarlas todas", "Rechazar todas", "Rechazar todo", "Reject all", "Decline"):
            # Cartel de cookies: se elige la opción que rechaza las no esenciales.
            try:
                button = page.get_by_role("button", name=label)
                if await button.count():
                    await button.first.click(timeout=3000)
                    break
            except Exception:
                pass
        for _ in range(2):  # cierra carteles emergentes (bienvenida, novedades) que tapan el cuadro
            await page.keyboard.press("Escape")
        box = await first(page, conf["input"], timeout=30000)
        if box is None:
            raise JobError("No encontré dónde escribir. ¿La sesión de " + job["service"] + " sigue iniciada?",
                           await screenshot(page))
        if options.get("downloadOnly"):
            # Reintento de la descarga en un chat que ya tiene la imagen: no se genera de nuevo.
            await asyncio.sleep(4)
            element = None
            for selector in conf["response"]:
                matches = page.locator(selector)
                for i in range(await matches.count() - 1, -1, -1):
                    if await media_sources(page, matches.nth(i), conf):
                        element = matches.nth(i)
                        break
                if element is not None:
                    break
            files = await collect_images(page, element, conf)
            if not files:
                raise JobError("No pude bajar la imagen del chat: " + ("; ".join(LAST_IMAGE_PROBLEMS[:4]) or
                               "no hay imágenes en ese chat") + " | chat: " + page.url,
                               LOW_RES_PREVIEWS[:2] + await screenshot(page))
            return {"result": "Imagen recuperada del chat.", "files": files, "chatUrl": page.url}
        copies_before = await copy_count(page)
        _, before = await selector_text(page, conf)
        await send_prompt(page, box, job["prompt"])
        await asyncio.sleep(3)
        previous, stable, start = None, 0, time.time()
        previous_images, image_stable = -1, 0
        while time.time() - start < MAX_WAIT_SECONDS:
            await asyncio.sleep(2)
            element, text = await last_response(page, conf, job["prompt"], before)
            if options.get("expectImages"):
                count = len(await media_sources(page, element, conf))
                if count and count == previous_images and not await busy(page, conf["busy"]):
                    image_stable += 1
                    if image_stable >= 3:
                        break
                else:
                    image_stable = 0
                previous_images = count
                if await error_text(page, conf):
                    break
                continue
            if text and text == previous and not await busy(page, conf["busy"]):
                stable += 1
                finished = await copy_count(page) > copies_before + 1  # +1: el botón Copiar del propio pedido
                if (len(text) >= 20 and (stable >= 6 or (finished and stable >= 2))) or stable >= 15:
                    break
            else:
                stable = 0
            previous = text
        element, text = await last_response(page, conf, job["prompt"], before)
        if conf.get("strict") and element is None:
            raise JobError("No apareció la respuesta del sitio.", await screenshot(page))
        files = await collect_images(page, element, conf)
        problem = await error_text(page, conf)
        if not text and not files:
            raise JobError("El sitio no devolvió respuesta a tiempo.", await screenshot(page))
        result = clean(text, conf)
        if LIMIT_TEXT.search(result) and len(result) < 400:
            raise JobError("El servicio alcanzó el límite de su plan gratuito.", [])
        if options.get("expectImages") and not files:
            seen = len(await media_sources(page, element, conf))
            if seen:
                raise JobError(f"Se vieron {seen} imágenes pero no se pudieron bajar: " +
                               "; ".join(LAST_IMAGE_PROBLEMS[:4]) + " | chat: " + page.url +
                               " (reintentar con downloadOnly=true y ese chatUrl)",
                               LOW_RES_PREVIEWS[:2] + await screenshot(page))
            raise JobError("No se generó ninguna imagen. Lo que respondió el sitio: " +
                           ((problem or result or "(nada)")[:500]), await screenshot(page))
        if not result and not files:
            raise JobError("La respuesta quedó vacía (solo había texto de la interfaz).", await screenshot(page))
        return {"result": result, "files": files, "chatUrl": page.url}
    except JobError:
        raise
    except Exception as error:
        if "has been closed" in str(error) or "Target closed" in str(error):
            raise
        raise JobError(str(error).splitlines()[0][:300], await screenshot(page))
    finally:
        if not thread:
            await page.close()


async def serve():
    from playwright.async_api import async_playwright
    token = load_token()
    async with async_playwright() as playwright:
        context = await open_browser(playwright, visible=False)
        api = await playwright.request.new_context()
        print("Agente de navegador listo. Servicios:", ", ".join(SERVICES))

        async def heartbeat():
            # Mientras trabaja en un pedido largo (p. ej. voz en Colab) sigue avisando que la PC está prendida.
            while True:
                await asyncio.sleep(60)
                try:
                    await api_post(api, "/browser/ping", {"version": AGENT_VERSION}, token)
                except Exception:
                    pass

        asyncio.create_task(heartbeat())
        last_state = 0
        while True:
            if time.time() - last_state > STATE_EVERY:
                last_state = time.time()
                try:
                    # Copia de las sesiones para el respaldo en la nube cuando la PC esté apagada.
                    await api_post(api, "/browser/state", {"state": await context.storage_state()}, token)
                except Exception as error:
                    print("No se pudo guardar la copia de sesiones:", error)
            try:
                job = (await api_post(api, "/browser/next", {"services": list(SERVICES), "version": AGENT_VERSION}, token)).get("job")
            except Exception as error:
                print("Servidor no disponible:", error)
                await asyncio.sleep(30)
                continue
            if not job:
                await asyncio.sleep(POLL_SECONDS)
                continue
            print("Pedido", job["id"], "->", job["service"])
            try:
                apply_site_config((await api_post(api, "/browser/config", {}, token)).get("services"))
            except Exception as error:
                print("Sin configuración del servidor; uso la local:", error)
            for attempt in range(2):
                try:
                    outcome = await run_job(context, job)
                    try:
                        in_drive = save_to_drive(job, outcome.get("files"))
                    except Exception as error:
                        print("No pude guardar en Drive; subo al servidor:", error)
                        in_drive = None
                    if in_drive:
                        outcome = {**outcome, "files": in_drive}
                    else:
                        outcome = {**outcome, "files": await upload_files(
                            api, job["id"], outcome.get("files"), {"authorization": "Bearer " + token})}
                    await api_post(api, "/browser/complete", {"id": job["id"], **outcome}, token)
                    break
                except Exception as error:
                    closed = "has been closed" in str(error) or "Target closed" in str(error)
                    if closed and attempt == 0:
                        # El Chrome del agente se cerró: se reabre y se reintenta el mismo pedido.
                        print("Chrome se cerró; lo reabro y reintento.")
                        try:
                            await context.close()
                        except Exception:
                            pass
                        context = await open_browser(playwright, visible=False)
                        continue
                    await api_post(api, "/browser/complete", {"id": job["id"], "error": str(error),
                                                              "files": getattr(error, "files", [])}, token)
                    break


async def cloud():
    """Corre UN pedido en GitHub Actions con las sesiones copiadas de la PC (ticket de un solo uso)."""
    from playwright.async_api import async_playwright
    ticket = os.environ["TICKET"]
    async with async_playwright() as playwright:
        api = await playwright.request.new_context()
        response = await api.post(SERVER + "/browser/cloud/start", data={"ticket": ticket}, timeout=60000)
        payload = await response.json()
        job, state = payload.get("job"), payload.get("state")
        try:
            config = await api.post(SERVER + "/browser/cloud/config", data={"ticket": ticket}, timeout=30000)
            apply_site_config((await config.json()).get("services"))
        except Exception:
            pass
        if not job or not state:
            return
        try:
            browser = await playwright.chromium.launch(channel="chrome", headless=False,
                                                       args=["--disable-blink-features=AutomationControlled"],
                                                       ignore_default_args=["--enable-automation"])
        except Exception:
            browser = await playwright.chromium.launch(headless=False)
        context = await browser.new_context(storage_state=state, viewport={"width": 1280, "height": 900},
                                            accept_downloads=True,
                                            locale="es-AR", timezone_id="America/Argentina/Buenos_Aires")
        try:
            outcome = await run_job(context, job)
            outcome = {**outcome, "files": await upload_files(api, job["id"], outcome.get("files"), {"x-ticket": ticket})}
            await api.post(SERVER + "/browser/cloud/complete", data={"ticket": ticket, **outcome}, timeout=60000)
        except Exception as error:
            await api.post(SERVER + "/browser/cloud/complete",
                           data={"ticket": ticket, "error": str(error)[:500], "files": getattr(error, "files", [])},
                           timeout=60000)
        finally:
            await browser.close()


async def login():
    from playwright.async_api import async_playwright
    async with async_playwright() as playwright:
        context = await open_browser(playwright, visible=True)
        for conf in SERVICES.values():
            page = await context.new_page()
            await page.goto(conf["url"])
        print("Iniciá sesión en cada pestaña y después cerrá la ventana.")
        await context.wait_for_event("close", timeout=0)


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else "run"
    if command == "pair":
        if len(sys.argv) < 3:
            sys.exit("Uso: python agent.py pair CODIGO")
        token = http("/browser/pair", {"code": sys.argv[2], "name": os.environ.get("COMPUTERNAME", "pc")})["token"]
        HOME.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps({"token": token}))
        print("PC vinculada.")
    elif command == "cloud":
        asyncio.run(cloud())
    elif command == "login":
        asyncio.run(login())
    else:
        asyncio.run(serve())


if __name__ == "__main__":
    main()
