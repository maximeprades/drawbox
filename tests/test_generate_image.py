"""Image generation routes every model through AI Gateway."""

import base64
import logging
from io import BytesIO
from types import SimpleNamespace

import pytest
from openai.types.chat.chat_completion import ChatCompletion
from PIL import Image

import drawbox_core


def _png_bytes(size=(16, 16), color=0):
    buf = BytesIO()
    Image.new("L", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _gateway_client(monkeypatch, images_generate=None, chat_create=None):
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "vck-test")

    class FakeClient:
        options = {}
        options_history = []

        def __init__(self, **_kwargs):
            self.images = SimpleNamespace(generate=images_generate)
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(create=chat_create),
            )

        def with_options(self, **options):
            FakeClient.options = options
            FakeClient.options_history.append(options)
            return self

    monkeypatch.setattr(drawbox_core, "OpenAI", FakeClient)
    drawbox_core.apply_api_keys()
    return FakeClient


def test_generate_image_requires_gateway_key(drawbox_dir, monkeypatch):
    monkeypatch.delenv("AI_GATEWAY_API_KEY", raising=False)
    drawbox_core.apply_api_keys()
    with pytest.raises(RuntimeError, match="AI_GATEWAY_API_KEY"):
        drawbox_core.generate_image("a cat", model="google/gemini-3.1-flash-image")


@pytest.mark.parametrize("model", ["openai/gpt-image-2",
                                   "google/gemini-3.1-flash-image"])
def test_image_calls_are_capped_and_not_retried(drawbox_dir, monkeypatch, model):
    png = base64.b64encode(_png_bytes()).decode()
    images = lambda **kw: SimpleNamespace(data=[SimpleNamespace(b64_json=png, url=None)])
    chat = lambda **kw: SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=None, images=[
            {"image_url": {"url": f"data:image/png;base64,{png}"}}]),
        finish_reason="stop")])
    fake = _gateway_client(monkeypatch, images_generate=images, chat_create=chat)
    drawbox_core.generate_image("a cat", model=model)
    assert fake.options == {"timeout": drawbox_core.IMAGE_TIMEOUT_S, "max_retries": 0}
    assert len(fake.options_history) == 1
    assert drawbox_core.IMAGE_TIMEOUT_S < 120  # gunicorn worker timeout


def test_generate_image_rejects_unknown_model(drawbox_dir, monkeypatch):
    _gateway_client(monkeypatch)
    with pytest.raises(ValueError, match="unsupported model"):
        drawbox_core.generate_image("a cat", model="not-a-model")


def test_generate_gpt_image_uses_gateway_slug(drawbox_dir, monkeypatch):
    png = _png_bytes()
    seen = {}

    def fake_generate(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(data=[SimpleNamespace(
            b64_json=base64.b64encode(png).decode(), url=None,
        )])

    _gateway_client(monkeypatch, images_generate=fake_generate)
    path = drawbox_core.generate_image("a rocket", model="openai/gpt-image-2")
    assert seen["model"] == "openai/gpt-image-2"
    assert seen["response_format"] == "b64_json"
    assert seen["prompt"].endswith("Child requested: a rocket")
    assert path.endswith(".png")


def test_generate_image_defaults_to_dashboard_model(drawbox_dir, monkeypatch):
    """No explicit model → the dashboard's image_model setting wins.

    The button daemon calls generate_image without a model; before this
    contract, it silently used the env default and ignored the dashboard.
    """
    png = _png_bytes()
    seen = {}

    def fake_generate(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(data=[SimpleNamespace(
            b64_json=base64.b64encode(png).decode(), url=None,
        )])

    _gateway_client(monkeypatch, images_generate=fake_generate)
    drawbox_core.save_settings({"image_model": "openai/gpt-image-2"})
    drawbox_core.generate_image("a rocket")
    assert seen["model"] == "openai/gpt-image-2"


def test_generate_image_remembers_the_last_page(drawbox_dir, monkeypatch):
    png = _png_bytes()

    def fake_generate(**kwargs):
        return SimpleNamespace(data=[SimpleNamespace(
            b64_json=base64.b64encode(png).decode(), url=None,
        )])

    _gateway_client(monkeypatch, images_generate=fake_generate)
    path = drawbox_core.generate_image("a rocket", model="openai/gpt-image-2")

    assert drawbox_core.LAST_IMAGE_FILE.exists()
    with open(path, "rb") as f:
        assert drawbox_core.LAST_IMAGE_FILE.read_bytes() == f.read()


def test_generate_flux_uses_gateway_slug(drawbox_dir, monkeypatch):
    png = _png_bytes()
    seen = {}

    def fake_generate(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(data=[SimpleNamespace(
            b64_json=base64.b64encode(png).decode(), url=None,
        )])

    _gateway_client(monkeypatch, images_generate=fake_generate)
    drawbox_core.generate_image("a boat", model="bfl/flux-2-klein-4b")
    assert seen["model"] == "bfl/flux-2-klein-4b"
    assert seen["response_format"] == "b64_json"


def test_generate_nano_banana_uses_chat_modalities(drawbox_dir, monkeypatch):
    png = _png_bytes()
    data_url = "data:image/png;base64," + base64.b64encode(png).decode()
    seen = {}

    def fake_create(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            images=[SimpleNamespace(
                type="image_url",
                image_url=SimpleNamespace(url=data_url),
            )],
            content=None,
        ))])

    _gateway_client(monkeypatch, chat_create=fake_create)
    drawbox_core.generate_image("a kitty", model="google/gemini-3.1-flash-image")
    assert seen["model"] == "google/gemini-3.1-flash-image"
    assert seen["extra_body"]["modalities"] == ["text", "image"]
    assert seen["extra_body"]["providerOptions"]["google"]["imageConfig"]["aspectRatio"] == "3:4"


def test_generate_catalog_model_by_gateway_id(drawbox_dir, monkeypatch):
    png = _png_bytes()
    seen = {}

    def fake_generate(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(data=[SimpleNamespace(
            b64_json=base64.b64encode(png).decode(), url=None,
        )])

    _gateway_client(monkeypatch, images_generate=fake_generate)
    path = drawbox_core.generate_image("a cat", model="bfl/flux-pro-1.1")
    assert seen["model"] == "bfl/flux-pro-1.1"
    assert seen["response_format"] == "b64_json"
    assert path.endswith(".png")


def test_generate_catalog_chat_model_by_gateway_id(drawbox_dir, monkeypatch):
    png = _png_bytes()
    data_url = "data:image/png;base64," + base64.b64encode(png).decode()
    seen = {}

    def fake_create(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            images=[SimpleNamespace(
                type="image_url",
                image_url=SimpleNamespace(url=data_url),
            )],
            content=None,
        ))])

    _gateway_client(monkeypatch, chat_create=fake_create)
    drawbox_core.generate_image("a dog", model="google/gemini-3-pro-image")
    assert seen["model"] == "google/gemini-3-pro-image"
    assert seen["extra_body"]["modalities"] == ["text", "image"]
    assert seen["extra_body"]["providerOptions"]["google"]["imageConfig"]["aspectRatio"] == "3:4"


def test_image_routes_are_catalog_only():
    assert "nano-banana" not in drawbox_core.IMAGE_ROUTES
    assert "flux-schnell" not in drawbox_core.IMAGE_ROUTES
    assert "gpt-image" not in drawbox_core.IMAGE_ROUTES
    assert set(drawbox_core.GATEWAY_IMAGE_CATALOG.values()) == {"chat", "images"}
    for slug, api in drawbox_core.GATEWAY_IMAGE_CATALOG.items():
        route_api, route_slug, _kwargs = drawbox_core.IMAGE_ROUTES[slug]
        assert route_api == api
        assert route_slug == slug
    assert drawbox_core.SUPPORTED_MODELS == tuple(drawbox_core.GATEWAY_IMAGE_CATALOG)
    assert drawbox_core.resolve_image_model("nano-banana") == \
        "google/gemini-3.1-flash-image"
    assert drawbox_core.resolve_image_model("gpt-image") == "openai/gpt-image-2"


def test_chat_no_image_error_surfaces_model_answer(caplog):
    completion = SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content="I cannot draw that"),
        finish_reason="content_filter",
    )])

    with caplog.at_level(logging.ERROR, logger="drawbox"), \
            pytest.raises(RuntimeError) as excinfo:
        drawbox_core._image_bytes_from_chat(completion)

    assert str(excinfo.value).startswith("No image in gateway chat response")
    assert "I cannot draw that" in str(excinfo.value)
    assert "content_filter" in str(excinfo.value)
    assert "I cannot draw that" in caplog.text


@pytest.mark.parametrize("provider", ["vertex", "google"])
@pytest.mark.parametrize("empty_images", [False, True])
def test_chat_no_image_error_surfaces_provider_rejection(
        caplog, provider, empty_images):
    explanation = (
        "Unable to show the generated image due to interests of third-party "
        "content providers. Please edit your prompt and try again. If you "
        "think this was an error, send feedback. Support code: 35561575."
    )
    message = {
        "role": "assistant",
        "content": None,
        "provider_metadata": {
            provider: {"finishMessage": explanation, "unrelated": "DO_NOT_LOG"},
            "image_payload": "data:image/png;base64,DO_NOT_LOG",
        },
    }
    if empty_images:
        message["images"] = []
    # SDK response parsing permits provider-specific finish reasons, unlike
    # strict model_validate(), and keeps extra provider metadata as raw dicts.
    completion = ChatCompletion.construct(
        id="chatcmpl-rejected",
        object="chat.completion",
        created=0,
        model="google/gemini-3.1-flash-lite-image",
        choices=[{"index": 0, "message": message, "finish_reason": "other"}],
    )
    assert isinstance(completion.choices[0].message.provider_metadata, dict)

    with caplog.at_level(logging.ERROR, logger="drawbox"), \
            pytest.raises(RuntimeError) as excinfo:
        drawbox_core._image_bytes_from_chat(completion)

    error = str(excinfo.value)
    assert error.startswith("No image in gateway chat response")
    for diagnostic in ("finish_reason='other'", explanation,
                       "chatcmpl-rejected", completion.model):
        assert diagnostic in error
        assert diagnostic in caplog.text
    for excluded in ("DO_NOT_LOG", "base64", "unrelated", "image_payload"):
        assert excluded not in error
        assert excluded not in caplog.text


def test_chat_no_image_error_bounds_provider_details(caplog):
    completion = SimpleNamespace(
        id="i" * 301,
        model="m" * 301,
        choices=[SimpleNamespace(
            message=SimpleNamespace(
                content=None,
                refusal="r" * 301,
                provider_metadata={"vertex": {"finishMessage": "f" * 301}},
            ),
            finish_reason="other",
        )],
    )

    with caplog.at_level(logging.ERROR, logger="drawbox"), \
            pytest.raises(RuntimeError) as excinfo:
        drawbox_core._image_bytes_from_chat(completion)

    error = str(excinfo.value)
    for marker in ("i", "m", "r", "f"):
        assert marker * 300 in error
        assert marker * 301 not in error
        assert marker * 301 not in caplog.text
    assert "refusal=" in error
    assert len(error) < 1400


def _gateway_chat_completion(png, finish_reason="stop", content=None):
    """Build the real OpenAI SDK object the gateway client returns."""
    data_url = "data:image/png;base64," + base64.b64encode(png).decode()
    return ChatCompletion.model_validate({
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "google/gemini-3.1-flash-image",
        "choices": [{
            "index": 0,
            "message": {
                "role": "assistant",
                "content": content,
                "images": [{
                    "type": "image_url",
                    "image_url": {"url": data_url},
                }],
            },
            "finish_reason": finish_reason,
        }],
    })


def test_image_bytes_from_chat_reads_sdk_dict_images():
    png = _png_bytes()
    completion = _gateway_chat_completion(png)
    # This is the Pi failure: finish_reason=stop, content empty, images as
    # dicts. Attribute-style access raises and used to look like "no image".
    assert isinstance(completion.choices[0].message.images[0], dict)
    with pytest.raises(AttributeError):
        completion.choices[0].message.images[0].image_url
    assert drawbox_core._image_bytes_from_chat(completion) == png


def test_generate_nano_banana_reads_sdk_dict_images(drawbox_dir, monkeypatch):
    png = _png_bytes()

    def fake_create(**_kwargs):
        return _gateway_chat_completion(png)

    _gateway_client(monkeypatch, chat_create=fake_create)
    path = drawbox_core.generate_image("a kitty", model="google/gemini-3.1-flash-image")
    assert path.endswith(".png")


def _empty_chat_completion():
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=None, images=[]), finish_reason="other",
    )])


def test_google_no_image_falls_back_once_with_same_prompt(drawbox_dir, monkeypatch,
                                                        caplog):
    calls, processed, remembered = [], [], []
    png = _png_bytes()
    caplog.set_level(logging.INFO, logger="drawbox")

    def primary(**kwargs):
        calls.append(kwargs)
        return _empty_chat_completion()

    def fallback(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(data=[SimpleNamespace(
            b64_json=base64.b64encode(png).decode(),
        )])

    def postprocess(data):
        processed.append(data)
        return "/tmp/fallback.png"

    fake = _gateway_client(monkeypatch, chat_create=primary, images_generate=fallback)
    clock = iter([10.0, 17.0])
    monkeypatch.setattr(drawbox_core.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(drawbox_core, "_postprocess", postprocess)
    monkeypatch.setattr(drawbox_core, "_remember_last_image", remembered.append)
    google = "google/gemini-3.1-flash-lite-image"
    drawbox_core.save_settings({"image_model": google})

    assert drawbox_core.generate_image("Hulk and Spidey, please") == "/tmp/fallback.png"

    assert [call["model"] for call in calls] == [
        google, "spacexai/grok-imagine-image-2.0",
    ]
    assert calls[1]["prompt"] == calls[0]["messages"][0]["content"]
    assert calls[1]["prompt"].endswith("Child requested: Hulk and Spidey, please")
    assert calls[1]["response_format"] == "b64_json"
    assert calls[1]["n"] == 1
    assert fake.options_history == [
        {"timeout": 100, "max_retries": 0},
        {"timeout": 93, "max_retries": 0},
    ]
    assert processed == [png]
    assert remembered == ["/tmp/fallback.png"]
    assert drawbox_core.load_settings()["image_model"] == google
    assert "gateway image spacexai/grok-imagine-image-2.0 responded" in caplog.text


@pytest.mark.parametrize("model", ["openai/gpt-image-2", "example/chat-image"])
def test_non_google_no_image_does_not_fall_back(drawbox_dir, monkeypatch, model):
    calls = []

    def chat(**kwargs):
        calls.append(kwargs["model"])
        return _empty_chat_completion()

    def images(**kwargs):
        calls.append(kwargs["model"])
        return SimpleNamespace(data=[])

    monkeypatch.setitem(drawbox_core.IMAGE_ROUTES, "example/chat-image",
                        ("chat", "example/chat-image", {}))
    _gateway_client(monkeypatch, chat_create=chat, images_generate=images)

    with pytest.raises(RuntimeError, match="No image"):
        drawbox_core.generate_image("a cat", model=model)

    assert calls == [model]


@pytest.mark.parametrize("error", [ConnectionError("network"),
                                  TimeoutError("timed out"),
                                  RuntimeError("unauthorized")])
def test_google_request_errors_do_not_fall_back(drawbox_dir, monkeypatch, error):
    def primary(**_kwargs):
        raise error

    fake = _gateway_client(monkeypatch, chat_create=primary)
    with pytest.raises(type(error)) as excinfo:
        drawbox_core.generate_image("a cat", model="google/gemini-3.1-flash-image")

    assert excinfo.value is error
    assert len(fake.options_history) == 1


@pytest.mark.parametrize("elapsed", [100.0, 101.0])
def test_google_no_image_does_not_fall_back_after_budget(drawbox_dir, monkeypatch,
                                                       elapsed):
    fake = _gateway_client(monkeypatch, chat_create=lambda **kw: _empty_chat_completion())
    clock = iter([0.0, elapsed])
    monkeypatch.setattr(drawbox_core.time, "monotonic", lambda: next(clock))

    with pytest.raises(drawbox_core.GatewayNoImageError, match="finish_reason='other'"):
        drawbox_core.generate_image("a cat", model="google/gemini-3.1-flash-image")

    assert len(fake.options_history) == 1


@pytest.mark.parametrize("fallback_error", [None, TimeoutError("Grok timed out")])
def test_google_fallback_failure_is_not_retried(drawbox_dir, monkeypatch, caplog,
                                              fallback_error):
    calls = []

    def fallback(**kwargs):
        calls.append(kwargs["model"])
        if fallback_error:
            raise fallback_error
        return SimpleNamespace(data=[])

    fake = _gateway_client(monkeypatch,
                           chat_create=lambda **kw: _empty_chat_completion(),
                           images_generate=fallback)
    expected = type(fallback_error) if fallback_error else RuntimeError
    with pytest.raises(expected) as excinfo:
        drawbox_core.generate_image("a cat", model="google/gemini-3.1-flash-image")

    assert "finish_reason='other'" in caplog.text
    if fallback_error:
        assert excinfo.value is fallback_error
    else:
        assert "No image in gateway images response" in str(excinfo.value)
    assert calls == ["spacexai/grok-imagine-image-2.0"]
    assert len(fake.options_history) == 2
    assert not drawbox_core.LAST_IMAGE_FILE.exists()
