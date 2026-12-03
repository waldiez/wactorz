# SPDX-License-Identifier: Apache-2.0
"""BedrockProvider — every model Amazon Bedrock serves, through its Converse API.

Converse speaks one message, tool and reasoning shape for all of Bedrock's
models, so one provider covers Claude, Amazon's own models, and the other
vendors' alike. A model's own settings that Converse has no field for go in
``additionalModelRequestFields``.

What AWS decides is left to AWS. The model id is sent as given (a base id, an
inference profile such as ``eu.`` or ``global.``, or an ARN); nothing here
guesses a region, a prefix or an endpoint from it. Credentials come from
botocore's own chain (environment keys, profiles, SSO, roles, and Bedrock API
keys in ``AWS_BEARER_TOKEN_BEDROCK``), so no credential source has a code path
of its own here.

The client is aiobotocore's, a botocore over aiohttp: a request is awaited on
the event loop and a cancelled one stops. botocore's own retries are off,
because every provider's attempts are counted and paced in ``llm.retry``.
"""

import base64
import binascii
import contextlib
import json
import logging
import re
from collections.abc import AsyncIterator, Mapping
from typing import Any

from ..attachments import UNREADABLE
from ..base import LLMProvider, ToolCall, ToolCompletion, _resolve_temperature
from ..pricing import calc_cost
from ..retry import attempt_timeout
from .anthropic import no_reasoning

logger: logging.Logger = logging.getLogger(__name__)

#: How many output tokens a request asks for when its caller names no limit.
#: A reasoning model spends its budget on hidden reasoning first, so a small
#: limit can leave no room for the answer at all.
DEFAULT_MAX_TOKENS = 16384

#: Seconds to wait for a connection to Bedrock before giving up on it.
CONNECT_TIMEOUT_S = 10.0

#: How long a response may take to arrive when no attempt timeout is set. The
#: attempt timeout bounds every request in ``llm.retry``; this bounds the socket.
READ_TIMEOUT_S = 600.0

#: The image formats Converse takes, by media type.
_IMAGE_FORMATS = {
    "image/png": "png",
    "image/jpeg": "jpeg",
    "image/gif": "gif",
    "image/webp": "webp",
}

#: The document formats Converse takes, by media type.
_DOCUMENT_FORMATS = {
    "application/pdf": "pdf",
    "text/csv": "csv",
    "application/msword": "doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.ms-excel": "xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "text/html": "html",
    "text/plain": "txt",
    "text/markdown": "md",
}

#: The keys of a Converse content block. A list content made only of blocks
#: like these is this provider's own assistant turn coming back in a tool loop,
#: and is sent as it came: reasoning blocks must return unchanged.
_CONVERSE_BLOCK_KEYS = frozenset(
    {"text", "image", "document", "toolUse", "toolResult", "reasoningContent", "cachePoint"}
)

#: Why a request ended, in the words a reader of a refusal needs.
_STOPPED_WITHOUT_TEXT = {
    "max_tokens": "the output limit was reached before any answer (raise max_tokens)",
    "guardrail_intervened": "a guardrail stopped the answer",
    "content_filtered": "the answer was filtered",
    "malformed_model_output": "the model's output could not be read",
    "malformed_tool_use": "the model asked for a tool in a form that could not be read",
    "model_context_window_exceeded": "the conversation is longer than the model's context window",
}


class BedrockError(Exception):
    """A request Bedrock refused or failed, with what to do about it.

    ``status_code`` is what ``llm.retry`` reads to decide whether another attempt
    can help: Bedrock's throttling and server errors can, a refusal cannot.
    """

    def __init__(self, message: str, status_code: int | None = None, code: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code

    @classmethod
    def from_aws(cls, code: str, status: int | None, detail: str, model: str) -> "BedrockError":
        """The error Bedrock answered with, said with what to do about it."""
        detail = detail.strip().rstrip(".")
        hint = _profile_hint(model) if _wants_a_profile(detail) else _HINTS.get(code, "")
        said = f"Bedrock refused {model!r}: {code or 'error'}: {detail}"
        return cls(f"{said}. {hint}." if hint else f"{said}.", status_code=status, code=code)

    @classmethod
    def no_region(cls) -> "BedrockError":
        """Neither the settings nor AWS's configuration name a region."""
        return cls(
            "No AWS region for Bedrock: set BEDROCK_REGION (or AWS_REGION, AWS_DEFAULT_REGION, "
            "or a region in the AWS profile)"
        )

    @classmethod
    def no_credentials(cls) -> "BedrockError":
        """AWS's credential chain found nothing."""
        return cls(
            "No AWS credentials for Bedrock: set AWS_PROFILE, AWS_ACCESS_KEY_ID and "
            "AWS_SECRET_ACCESS_KEY, or AWS_BEARER_TOKEN_BEDROCK, or run where a role is attached"
        )

    @classmethod
    def signed_out(cls, exc: Exception) -> "BedrockError":
        """The AWS sign-in (``aws login``, SSO) is missing or has run out."""
        return cls(
            f"The AWS sign-in for Bedrock is missing or has expired: sign in again "
            f"(aws login, or aws sso login) ({exc})"
        )

    @classmethod
    def credentials_failed(cls, exc: Exception) -> "BedrockError":
        """A credential source was configured and could not produce credentials."""
        return cls(f"AWS could not produce credentials for Bedrock: {exc}")

    @classmethod
    def bad_region(cls, exc: Exception) -> "BedrockError":
        """The region is not one AWS knows, or one without Bedrock."""
        return cls(f"The AWS region for Bedrock cannot be used: {exc} (check BEDROCK_REGION)")

    @classmethod
    def stopped(cls, model: str, reason: str) -> "BedrockError":
        """The model ended without a word of answer, for a reason worth saying."""
        return cls(f"{model!r} gave no answer: {_STOPPED_WITHOUT_TEXT.get(reason, reason)}")


#: What to do about each error Bedrock answers with, where there is something.
_HINTS = {
    "AccessDeniedException": (
        "Check that the AWS identity may call bedrock:InvokeModel, and that access to the "
        "model is granted in the Bedrock console (some vendors ask for a use-case form first)"
    ),
    "ResourceNotFoundException": (
        "Check the model id and region; a model may be served there only through an "
        "inference profile (an id starting with a geography such as eu. or global.)"
    ),
    "ValidationException": "The request was not accepted as sent; the detail says which part",
    "ThrottlingException": "The account's quota for this model is used up for now",
    "ModelNotReadyException": "The model is not ready yet; it may answer shortly",
    "ServiceQuotaExceededException": "The account's quota for this model is used up",
    "ExpiredTokenException": "The AWS credentials have expired; sign in again",
    "UnrecognizedClientException": "The AWS credentials were not recognised",
}


def _wants_a_profile(detail: str) -> bool:
    """Whether Bedrock refused a model id that it serves only through an inference profile."""
    return "inference profile" in detail.lower()


def _profile_hint(model: str) -> str:
    """How to name ``model`` through an inference profile, the id to try first included."""
    listing = (
        "aws bedrock list-inference-profiles --region <region> lists those this account can call"
    )
    found = _GEO_PREFIX.match(model)
    if found is not None or model.startswith("arn:"):
        return f"This profile does not serve it here; {listing}"
    return (
        f"Name it through an inference profile: the same id with a geography first, "
        f"such as global.{model} or eu.{model}; {listing}"
    )


#: An inference profile's geography at the front of a model id (``eu.``, ``us-gov.``, ``global.``).
_GEO_PREFIX = re.compile(r"^(?:global|[a-z]{2,4}(?:-gov)?)\.[a-z][a-z-]*\.")


def _image_block(source: Mapping[str, Any]) -> dict[str, Any] | None:
    """An attachment's image as a Converse image block, or None if Converse cannot take it."""
    image_format = _IMAGE_FORMATS.get(str(source.get("media_type") or ""))
    raw = _decoded(source)
    if image_format is None or raw is None:
        return None
    return {"image": {"format": image_format, "source": {"bytes": raw}}}


def _document_block(source: Mapping[str, Any], index: int) -> dict[str, Any] | None:
    """An attachment's document as a Converse document block, or None if Converse cannot take it.

    The name Bedrock asks for is shown to the model, and a file's own name is
    the person's words: a neutral one is sent instead. The note before the block
    already names the file.
    """
    document_format = _DOCUMENT_FORMATS.get(str(source.get("media_type") or ""))
    raw = _decoded(source)
    if document_format is None or raw is None:
        return None
    return {
        "document": {
            "format": document_format,
            "name": f"document {index}",
            "source": {"bytes": raw},
        }
    }


def _decoded(source: Mapping[str, Any]) -> bytes | None:
    """The bytes of a base64 attachment source, or None when there are none to read."""
    data = source.get("data")
    if not data:
        return None
    try:
        return base64.b64decode(str(data), validate=True)
    except (binascii.Error, ValueError):
        return None


def _content_blocks(content: Any) -> list[dict[str, Any]]:
    """A message's content as Converse content blocks.

    A string is one text block. A list is attachment blocks (the
    ``llm.attachments.to_blocks`` shape, with ``type``), or this provider's own
    blocks coming back, which pass through untouched.
    """
    if not isinstance(content, list):
        text = str(content or "")
        return [{"text": text}] if text else []
    blocks: list[dict[str, Any]] = []
    documents = 0
    for block in content:
        if not isinstance(block, dict):
            blocks.append({"text": str(block)})
            continue
        block_type = block.get("type")
        if block_type is None and len(block) == 1 and next(iter(block)) in _CONVERSE_BLOCK_KEYS:
            blocks.append(block)
        elif block_type == "text":
            if text := str(block.get("text") or ""):
                blocks.append({"text": text})
        elif block_type == "image":
            blocks.append(_image_block(block.get("source") or {}) or {"text": UNREADABLE})
        elif block_type == "document":
            documents += 1
            converted = _document_block(block.get("source") or {}, documents)
            blocks.append(converted or {"text": UNREADABLE})
        else:
            blocks.append({"text": json.dumps(block, default=str)})
    return blocks


def _tool_result(message: Mapping[str, Any]) -> dict[str, Any]:
    """A ``role: tool`` message as a Converse tool result block."""
    return {
        "toolResult": {
            "toolUseId": str(message.get("tool_call_id") or message.get("id") or ""),
            "content": [{"text": str(message.get("content", "")) or "(no output)"}],
            "status": "error" if message.get("is_error") else "success",
        }
    }


def converse_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Messages in the shared (OpenAI-like) shape as Converse messages.

    Converse wants the roles to alternate, and every result of one assistant
    turn's tool calls in the single user message that follows it, so turns of
    one role in a row are merged. A system message is the caller's to send as
    ``system``; one found here is dropped, as the other providers drop it.
    """
    converted: list[dict[str, Any]] = []
    for message in messages:
        role = message.get("role", "user")
        if role == "system":
            continue
        if role == "tool":
            role, blocks = "user", [_tool_result(message)]
        else:
            role = "assistant" if role == "assistant" else "user"
            blocks = _content_blocks(message.get("content", ""))
        if not blocks:
            continue
        if converted and converted[-1]["role"] == role:
            converted[-1]["content"].extend(blocks)
        else:
            converted.append({"role": role, "content": blocks})
    return converted


def converse_tools(tools: list[dict[str, Any]]) -> dict[str, Any]:
    """Tool definitions in the shared shape as a Converse ``toolConfig``."""
    specs = []
    for tool in tools:
        spec: dict[str, Any] = {
            "name": tool["name"],
            "inputSchema": {"json": tool.get("parameters") or {"type": "object", "properties": {}}},
        }
        # Converse refuses an empty description rather than ignoring it.
        if description := str(tool.get("description") or ""):
            spec["description"] = description
        specs.append({"toolSpec": spec})
    return {"tools": specs}


#: Models that refused ``temperature`` in this process, so later requests leave it out.
_learned_no_temperature: set[str] = set()

#: How Bedrock words a refusal of the field itself, as opposed to a value out of range,
#: which is a configuration error to surface rather than drop.
_FIELD_REFUSED = ("doesn't support", "does not support", "not supported", "unsupported")


def refuses_temperature(error: Exception) -> bool:
    """Whether ``error`` is Bedrock refusing ``temperature`` outright for this model."""
    said = str(error).lower()
    return (
        getattr(error, "code", "") == "ValidationException"
        and "temperature" in said
        and any(phrase in said for phrase in _FIELD_REFUSED)
    )


#: How another vendor's model on Bedrock is asked for the least reasoning it does, by a
#: substring of its id: the request fields to add. Kimi K3 reasons at `max` unless told
#: otherwise; its card says Converse passes `reasoning_effort` through in
#: `additionalModelRequestFields`, where `none` switches reasoning off. Ergo cannot stop
#: reasoning; Converse's own `outputConfig.effort` at `low`, its least, makes it reason
#: least of the fields it takes. A model listed nowhere is sent nothing rather than a
#: field it may refuse.
_VENDOR_NO_REASONING: tuple[tuple[str, dict[str, Any]], ...] = (
    ("moonshotai.kimi-k3", {"additionalModelRequestFields": {"reasoning_effort": "none"}}),
    ("amazon.ergo-", {"outputConfig": {"effort": "low"}}),
)


def _vendor_no_reasoning(model: str) -> dict[str, Any] | None:
    """The request fields that ask ``model`` for its least reasoning, or None to send none."""
    name = model.lower()
    return next(
        (
            {key: dict(value) for key, value in fields.items()}
            for family, fields in _VENDOR_NO_REASONING
            if family in name
        ),
        None,
    )


def _is_claude(model: str) -> bool:
    """Whether ``model`` names a Claude model: a base id, an inference profile, or an ARN naming one.

    Claude's way to stop reasoning is the Anthropic provider's; another vendor's is its
    model card's (`_VENDOR_NO_REASONING`).
    """
    return "anthropic.claude-" in model.lower()


def request_for(
    model: str, messages: list[dict[str, Any]], system: str, kwargs: Mapping[str, Any]
) -> dict[str, Any]:
    """The Converse request for one call: the model, the turns, and the settings asked for."""
    inference: dict[str, Any] = {"maxTokens": int(kwargs.get("max_tokens") or DEFAULT_MAX_TOKENS)}
    temperature = _resolve_temperature(dict(kwargs))
    if temperature is not None and model not in _learned_no_temperature:
        inference["temperature"] = temperature
    if stop := kwargs.get("stop"):
        inference["stopSequences"] = [stop] if isinstance(stop, str) else list(stop)
    request: dict[str, Any] = {
        "modelId": model,
        "messages": converse_messages(messages),
        "inferenceConfig": inference,
    }
    if system:
        request["system"] = [{"text": system}]
    if _is_claude(model) and kwargs.get("reasoning_effort") in (None, "none"):
        # As the Anthropic provider asks the same model: Claude that thinks by default is
        # told to stop, or, where it cannot, given the lowest effort.
        thinking, effort = no_reasoning(model)
        if thinking is not None:
            request["additionalModelRequestFields"] = {"thinking": thinking}
        if effort is not None:
            request["outputConfig"] = {"effort": effort}
    elif kwargs.get("reasoning_effort") == "none" and (least := _vendor_no_reasoning(model)):
        request.update(least)
    return request


def usage_of(model: str, usage: Mapping[str, Any] | None) -> dict[str, Any]:
    """Converse's token counts as the shared usage dict, priced."""
    usage = usage or {}
    input_tokens = int(usage.get("inputTokens") or 0)
    output_tokens = int(usage.get("outputTokens") or 0)
    counted: dict[str, Any] = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": calc_cost(model, input_tokens, output_tokens),
    }
    for ours, theirs in (
        ("cache_read_tokens", "cacheReadInputTokens"),
        ("cache_write_tokens", "cacheWriteInputTokens"),
    ):
        if usage.get(theirs):
            counted[ours] = int(usage[theirs])
    return counted


def read_output(response: Mapping[str, Any]) -> tuple[str, list[ToolCall], list[dict[str, Any]]]:
    """A Converse response's answer text, the tools it calls, and its blocks to send back.

    The blocks are the assistant turn as Bedrock wrote it, reasoning included,
    for the next turn of a tool loop: Converse refuses a conversation whose
    reasoning was changed or left out.
    """
    message = (response.get("output") or {}).get("message") or {}
    blocks: list[dict[str, Any]] = list(message.get("content") or [])
    texts: list[str] = []
    calls: list[ToolCall] = []
    for block in blocks:
        if "text" in block:
            texts.append(str(block["text"]))
        elif "toolUse" in block:
            use = block["toolUse"]
            arguments = use.get("input")
            calls.append(
                ToolCall(
                    id=str(use.get("toolUseId") or ""),
                    name=str(use.get("name") or ""),
                    arguments=arguments if isinstance(arguments, dict) else {},
                )
            )
    return "".join(texts).strip(), calls, blocks


def _error_parts(exc: Exception) -> tuple[str, int | None, str] | None:
    """The code, HTTP status and message of an error botocore raised for an answer, or None."""
    response = getattr(exc, "response", None)
    if not isinstance(response, Mapping):
        return None
    error = response.get("Error") or {}
    status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    return (
        str(error.get("Code") or type(exc).__name__),
        status if isinstance(status, int) else None,
        str(error.get("Message") or exc),
    )


#: botocore's names for "no region" and "no credentials", which carry no HTTP answer.
_NO_REGION = "NoRegionError"
_NO_CREDENTIALS = frozenset({"NoCredentialsError", "PartialCredentialsError"})

#: botocore's errors for a sign-in that is missing or has run out (``aws login``, SSO), by the
#: name of the class they derive from: the module cannot import botocore, an optional extra.
_SIGNED_OUT = frozenset({"LoginError", "SSOError", "TokenRetrievalError"})

#: botocore's errors for credentials a source could not produce (``credential_process``, a role).
_CREDENTIALS_FAILED = frozenset({"CredentialRetrievalError", "UnknownCredentialError"})

#: botocore's errors for a region it does not know, or one without Bedrock.
_BAD_REGION = frozenset({"UnknownRegionError", "InvalidRegionError", "ServiceNotInRegionError"})


def translated(exc: Exception, model: str) -> Exception:
    """The error to raise for ``exc``: a `BedrockError` saying what to do, or ``exc`` itself.

    A transport failure (a dropped connection, a timeout) is left as it is, so
    ``llm.retry`` recognises it.
    """
    name = type(exc).__name__
    if name == _NO_REGION:
        return BedrockError.no_region()
    if name in _NO_CREDENTIALS:
        return BedrockError.no_credentials()
    lineage = {kind.__name__ for kind in type(exc).__mro__}
    if lineage & _SIGNED_OUT:
        return BedrockError.signed_out(exc)
    if lineage & _CREDENTIALS_FAILED:
        return BedrockError.credentials_failed(exc)
    if lineage & _BAD_REGION:
        return BedrockError.bad_region(exc)
    parts = _error_parts(exc)
    if parts is None:
        return exc
    code, status, detail = parts
    return BedrockError.from_aws(code, status, detail, model)


#: The in-stream error events, by their key, with the status Bedrock gives each.
_STREAM_ERRORS = {
    "internalServerException": 500,
    "modelStreamErrorException": 424,
    "serviceUnavailableException": 503,
    "throttlingException": 429,
    "validationException": 400,
}


def stream_error(event: Mapping[str, Any], model: str) -> BedrockError | None:
    """The error an in-stream event reports, or None for an ordinary event."""
    for key, status in _STREAM_ERRORS.items():
        if key in event:
            detail = str((event[key] or {}).get("message") or key)
            code = key[0].upper() + key[1:]
            return BedrockError.from_aws(code, status, detail, model)
    return None


async def _checked(
    events: AsyncIterator[Mapping[str, Any]], model: str
) -> AsyncIterator[Mapping[str, Any]]:
    """The events of a Converse stream, raising the first that reports an error."""
    async for event in events:
        if (error := stream_error(event, model)) is not None:
            raise error
        yield event


class BedrockProvider(LLMProvider):
    """Amazon Bedrock through the Converse API. Install: pip install 'wactorz[bedrock]'.

    ``model`` is a Bedrock model id as the account calls it: a base id
    (``amazon.nova-pro-v1:0``), an inference profile (``eu.anthropic.claude-haiku-5-5``,
    ``global.amazon.ergo-1.0``), or an ARN. ``region`` is None to take AWS's own
    configuration (``AWS_DEFAULT_REGION``, the profile's region).
    """

    def __init__(self, model: str, region: str | None = None) -> None:
        # Imported here, so a missing extra is refused when the provider is built.
        from aiobotocore.config import AioConfig  # optional dependency: the `bedrock` extra
        from aiobotocore.session import get_session  # optional dependency: the `bedrock` extra

        self.model = model
        self.region: str | None = region or None
        self._config_class = AioConfig
        self._get_session = get_session
        self._client: Any = None
        self._stack = contextlib.AsyncExitStack()

    @classmethod
    def supports_blocks(cls) -> bool:
        """Images and documents become Converse blocks in ``converse_messages``."""
        return True

    # ── Transport ────────────────────────────────────────────────────────────

    async def _bedrock(self) -> Any:
        """The bedrock-runtime client, opened on first use and kept for the process."""
        if self._client is not None:
            return self._client
        timeout = attempt_timeout()
        config = self._config_class(
            connect_timeout=CONNECT_TIMEOUT_S,
            read_timeout=timeout if timeout is not None else READ_TIMEOUT_S,
            # `total_max_attempts`, not `max_attempts`: in a client config botocore reads
            # `max_attempts` as retries and adds the first request to it.
            retries={"total_max_attempts": 1, "mode": "standard"},
        )
        try:
            self._client = await self._stack.enter_async_context(
                self._get_session().create_client(
                    "bedrock-runtime", region_name=self.region, config=config
                )
            )
        except Exception as exc:
            raise translated(exc, self.model) from exc
        return self._client

    async def aclose(self) -> None:
        """Close the client, if one was opened; the next request opens another."""
        self._client = None
        await self._stack.aclose()

    async def _converse(self, request: dict[str, Any]) -> Mapping[str, Any]:
        client = await self._bedrock()
        return await self._send(client.converse, request)

    async def _send(self, call: Any, request: dict[str, Any]) -> Any:
        """``call(**request)``, its error said with what to do.

        A model that refuses ``temperature`` is asked once more without it, and
        is remembered, so the rest of the process leaves it out from the start.
        """
        try:
            return await self._sent(call, request)
        except BedrockError as error:
            inference = request.get("inferenceConfig") or {}
            if "temperature" not in inference or not refuses_temperature(error):
                raise
            inference.pop("temperature")
            _learned_no_temperature.add(self.model)
            logger.warning(
                "[bedrock] %s does not accept `temperature`; retrying without it "
                "and leaving it out for the rest of this process",
                self.model,
            )
            return await self._sent(call, request)

    async def _sent(self, call: Any, request: dict[str, Any]) -> Any:
        try:
            return await call(**request)
        except Exception as exc:
            error = translated(exc, self.model)
            if error is exc:
                raise
            raise error from exc

    # ── Calls ────────────────────────────────────────────────────────────────

    def _answer(
        self, response: Mapping[str, Any]
    ) -> tuple[str, list[ToolCall], list[dict[str, Any]]]:
        """The answer of ``response``, or a refusal when the model ended with none."""
        text, calls, blocks = read_output(response)
        reason = str(response.get("stopReason") or "")
        if not text and not calls and reason in _STOPPED_WITHOUT_TEXT:
            raise BedrockError.stopped(self.model, reason)
        return text, calls, blocks

    async def _complete(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> tuple[str, dict[str, Any]]:
        response = await self._converse(request_for(self.model, messages, system, kwargs))
        text, _calls, _blocks = self._answer(response)
        return text, usage_of(self.model, response.get("usage"))

    async def _complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system: str = "",
        **kwargs: Any,
    ) -> ToolCompletion:
        request = request_for(self.model, messages, system, kwargs)
        if tools:
            request["toolConfig"] = converse_tools(tools)
        response = await self._converse(request)
        text, calls, blocks = self._answer(response)
        return ToolCompletion(
            content=text,
            usage=usage_of(self.model, response.get("usage")),
            tool_calls=calls,
            assistant_message={"role": "assistant", "content": blocks},
        )

    async def _stream(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> AsyncIterator[str | dict[str, Any]]:
        """Yield text as it arrives; the last item is the usage dict.

        A failure before any text is raised, so ``llm.retry`` may try again; one
        after is reported in the last item, since a second attempt would repeat
        what the reader already has.
        """
        client = await self._bedrock()
        request = request_for(self.model, messages, system, kwargs)
        response = await self._send(client.converse_stream, request)
        delivered = False
        usage: Mapping[str, Any] | None = None
        reason = ""
        failure: str | None = None
        try:
            async for event in _checked(response["stream"], self.model):
                delta = (event.get("contentBlockDelta") or {}).get("delta") or {}
                if text := delta.get("text"):
                    delivered = True
                    yield str(text)
                if "messageStop" in event:
                    reason = str(event["messageStop"].get("stopReason") or "")
                if "metadata" in event:
                    usage = event["metadata"].get("usage")
        except Exception as exc:
            if not delivered:
                raise
            failure = str(exc)
            logger.warning("[bedrock] %s: the stream broke after some text: %s", self.model, exc)
        if not delivered and not failure and reason in _STOPPED_WITHOUT_TEXT:
            raise BedrockError.stopped(self.model, reason)
        final = usage_of(self.model, usage)
        if failure:
            final["error"] = failure
        yield final
