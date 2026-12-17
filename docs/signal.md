# Signal bot

The bot routes Signal messages to local models, MCP tools, and custom skills.
`services/signal-bot/Dockerfile` builds a pinned uoltz fork with the integration patches
in this repository. Speech uses audio-api; media downloads use yt-dlp-service.
Each model turn receives the current date and time in `LOCAL_TIMEZONE` (UTC by
default), including follow-up turns. Set `LOCAL_TIMEZONE` in the stack `.env` to
the timezone whose local date the bot should use for "today".

## Setup

Copy `examples/env/signal-bot.env.example` to `signal-bot.env`. Configure `SIGNAL_NUMBER`,
`BRIEFING_RECIPIENT`, and any integration credentials. Set `ALLOWED_NUMBERS` to
restrict senders; an unset list allows anyone who messages the account.

Start the transport and link an existing Signal account:

```bash
docker compose -f docker-compose.server.yml up -d signal-api
docker exec -it signal-api signal-cli-rest-api link -n "local-ai-bot"
```

Account state persists in the `signal-cli-data` volume. Then start the bot:

```bash
docker compose -f docker-compose.server.yml up -d --build signal-bot
```

Groups activate the bot through `BOT_GROUP_PREFIX` or a mention of its number.
Set the prefix in the local environment file. Cross-host URLs and optional
presentation settings are listed in [deployment configuration](deployment.md).

## Skills

Custom skills live in `services/signal-bot/skills/`. Each directory provides a
`skill.yaml` manifest and Python implementation, discovered at startup. Shared
skill helpers live in `_shared/`. Images bundle skills outside the persistent
bot data directory, at `/app/custom_skills`; browser voice uses `/app/skills`.

Both clients load only `module:function` entries listed under `tools`. Optional
`runtimes: [signal]` or `runtimes: [voice]` restricts discovery; omitting it enables
both. Image generation is Signal-only because it requires conversation context
and Signal delivery. Unlisted Python files, including tests, are never scanned
for tools. Rebuild after changing manifests or implementation, or use the
[development override](../CONTRIBUTING.md#development).

| Skills | Purpose |
| --- | --- |
| arxiv, github, searxng, pdf | Research and document tools |
| google_maps, weather, time | Places, forecasts, and timezone tools |
| currency, finance | Exchange rates and market information |
| image_generation, image_search | Local generation/editing and image identification |
| music_download, music_library | Download and search music under `MUSIC_HOST_DIR` |
| sample_download, voices_list, tts_clone | Create, list, and use reference voices |
| roast | Multi-speaker generated audio |

Manifests define the supported arguments. The bot exposes direct commands from
these skills; conversational tool use shares the same implementations. See
[image generation](qwen-image-2.1.md) and [audio](audio.md) for their APIs.

Image attachments and image-search uploads accept up to 20 MiB per image. The
image-search HTTP limit includes room for base64 and JSON overhead. Retained
editing references also have a 16-megapixel limit.

Replies use the quoted message's original image when its attachment metadata
was received by the bot, including group messages that did not activate it.
The conversation-scoped metadata index survives restarts and retains up to 200
image messages for seven days. A quote thumbnail is used when the original is
unavailable and Signal supplies one. A reply's `latest` reference selects that
reply's image; unavailable quoted images never implicitly select another photo.
Conversation history, including earlier images, is preserved so the model can
resolve references to older content and compare explicitly selected images.
Unquoted messages distinguish retained images from new attachments. Retained
image references remain available for seven days, subject to the image-count limit.

HTML exports (`.htm`/`.html`) and text documents, including Markdown, CSV, JSON,
XML, and source files, are downloaded and included as text in the agent's
conversation. HTML tables retain their row and cell boundaries; scripts, styles,
and external resources are not executed or loaded. File contents are treated as
untrusted reference material, separate from the user's instructions. Send a
caption to ask about the files, or send files alone for a summary. PDFs continue
to use the `read_pdf` tool.

Text documents accept up to 2 MiB per file and four documents per message, with
a shared limit of 30,000 extracted characters. Truncation, unsupported formats,
and download failures are explicitly surfaced to the agent. Rebuild and redeploy
the signal-bot image to enable document attachments.

Video attachments accept one MP4, MOV, or WebM clip per message, up to 50 MiB,
two minutes, and 4K resolution. Send a caption to ask a question, or send just
the clip for a description. Images and a video can be attached together. The
bot sends video bytes through vLLM's `video_url` chat extension using the
currently loaded chat model; it does not switch models or preflight their
capabilities. Unsupported models and failed requests produce an explicit error.
Video understanding uses sampled visual frames; the audio track is not
transcribed. Normal conversation history keeps the clip available for follow-up
questions until history is trimmed or reset. Group uploads activate through the configured bot prefix or a mention, just
like images. You can also reply with the prefix or a mention to an earlier
group image or video, including uploads that did not activate the bot. Video
metadata is retained per conversation for seven days (up to 200 messages),
so replies fetch the exact original clip. If the original is unavailable, the
bot asks for it again; it does not analyze a video thumbnail as the clip. Rebuild and redeploy the signal-bot image to enable this support.

If model inference is unavailable, the bot chooses a response from the configured
offline-reply file. Supply a private file through `SIGNAL_OFFLINE_REPLIES_FILE`
to customize the wording; use one reply per line.

## Experimental calling

The Signal transport includes a pinned signal-call-tunnel build, PulseAudio, and
a call bridge. It accepts only the normalized `BRIEFING_RECIPIENT` number,
rejects concurrent calls, records incoming audio to temporary storage, plays a
locally generated greeting, and hangs up. Call audio does not enter the LLM.

`SIGNAL_CALL_GREETING` is a build-time setting. Rebuild signal-api to change it.
Inspect the bridge with:

```bash
docker exec signal-api supervisorctl status
docker exec signal-api tail -100 /var/log/signal-call-bridge.log
```

Validate calling when changing signal-cli, RingRTC, or the tunnel revision.
