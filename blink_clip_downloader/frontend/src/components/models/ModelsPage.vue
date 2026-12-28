<script setup lang="ts">
import Button from 'primevue/button'
import Card from 'primevue/card'
import PageIntro from '../layout/PageIntro.vue'

interface ProviderInfo {
  key: string
  name: string
  tagline: string
  configFields: string[]
  notes: string[]
  link: { href: string; label: string }
  // Local providers have no pricing to link to — a docs link takes that
  // button's place instead. 'kind' picks the icon/label in the template
  // rather than baking them into each entry, so all eight stay consistent.
  secondaryLink: { href: string; kind: 'pricing' | 'docs' }
}

const PROVIDERS: ProviderInfo[] = [
  {
    key: 'ollama',
    name: 'Ollama (Local/LAN)',
    tagline:
      'Sends frames to an Ollama server running a vision model on your local network. Free and fully private — no data leaves your home.',
    configFields: [
      'Ollama Server URL — URL of your Ollama server, e.g. http://192.168.1.10:11434',
      'Ollama Vision Model — vision model to use (e.g. llava:7b, llama3.2-vision:11b)',
    ],
    notes: [
      'Use "Fetch Models" on the AI tab to browse available models — only vision-capable models are shown, text-only models are filtered out.',
    ],
    link: { href: 'https://ollama.com/library', label: 'Browse Ollama models' },
    secondaryLink: { href: 'https://docs.ollama.com/', kind: 'docs' },
  },
  {
    key: 'ollama_cloud',
    name: 'Ollama Cloud',
    tagline:
      'Uses the Ollama Cloud API instead of a local server. It uses the same chat API format as local Ollama, so model selection and token counting work the same way.',
    configFields: [
      'Ollama Server URL — leave empty to use the default Ollama Cloud endpoint',
      'Ollama Vision Model — model name (same as local Ollama)',
      'Ollama Cloud API Key — API key from ollama.com/settings/keys',
    ],
    notes: [],
    link: { href: 'https://ollama.com/search?c=cloud', label: 'Browse Cloud models' },
    secondaryLink: { href: 'https://ollama.com/pricing', kind: 'pricing' },
  },
  {
    key: 'moondream_cloud',
    name: 'Moondream Cloud',
    tagline:
      'Sends frames to the Moondream Cloud API. Billed per request; reasoning mode is enabled by default for better spatial analysis.',
    configFields: ['Moondream API Key — API key from moondream.ai'],
    notes: ['Also supports fine-tuning — see the Fine-Tuning card on the AI tab (only shown for this provider).'],
    link: { href: 'https://docs.moondream.ai/api', label: 'Moondream Cloud API docs' },
    secondaryLink: { href: 'https://docs.moondream.ai/pricing/', kind: 'pricing' },
  },
  {
    key: 'moondream_local',
    name: 'Moondream Local (0.5B)',
    tagline: 'Runs Moondream directly on the host device via the Install button on the AI tab.',
    configFields: [],
    notes: [
      "Hardware note: on-device inference requires an NVIDIA CUDA or Apple Silicon GPU — pure-CPU inference is not offered by the moondream package's 1.x line. Most Home Assistant OS hosts have no GPU passed through to the add-on container, so this provider reports itself unavailable on them (both amd64 and aarch64). Use moondream_cloud or ollama instead if that applies to you.",
    ],
    link: { href: 'https://moondream.ai', label: 'moondream.ai' },
    secondaryLink: { href: 'https://docs.moondream.ai/running-locally/', kind: 'docs' },
  },
  {
    key: 'anthropic',
    name: 'Anthropic (Claude)',
    tagline: 'Uses the Anthropic Claude API for high-quality vision analysis. Billed per token.',
    configFields: [
      'Anthropic API Key — API key from console.anthropic.com',
      'Anthropic Model — Claude model to use, defaults to claude-haiku-4-5',
    ],
    notes: [
      'Claude models receive a dedicated system prompt that separates role/format instructions from user content, improving JSON compliance. claude-haiku-4-5 is the default as the most cost-effective option.',
    ],
    link: { href: 'https://console.anthropic.com', label: 'console.anthropic.com' },
    secondaryLink: { href: 'https://platform.claude.com/docs/en/about-claude/pricing', kind: 'pricing' },
  },
  {
    key: 'openai',
    name: 'OpenAI (GPT)',
    tagline:
      'Uses the OpenAI API for vision analysis. Billed per token. Any OpenAI vision model is supported (GPT-4o, GPT-4.1, GPT-4-Turbo, GPT-5, and variants).',
    configFields: [
      'OpenAI API Key — API key from platform.openai.com',
      'OpenAI Model — GPT model to use, defaults to gpt-4o-mini',
    ],
    notes: [
      'GPT models use response_format: json_object to guarantee valid JSON output, and "high" image detail for better scene analysis. The o1/o3/o4-mini reasoning models and the entire GPT-5 family use max_completion_tokens instead of the legacy max_tokens parameter — handled automatically based on the model name.',
    ],
    link: { href: 'https://platform.openai.com', label: 'platform.openai.com' },
    secondaryLink: { href: 'https://developers.openai.com/api/docs/pricing', kind: 'pricing' },
  },
  {
    key: 'huggingface',
    name: 'Hugging Face',
    tagline:
      'Uses Hugging Face Inference Providers — one token, and any vision model its backends serve (Qwen, Gemma, GLM, and more). Billed per token to your Hugging Face account, at the rate of whichever backend serves the request.',
    configFields: [
      'Hugging Face API Token — a token with the Make calls to Inference Providers permission (left blank, the Hugging Face Token option is used instead)',
      'Hugging Face Model — org/name, optionally with :cheapest, :fastest or a backend name such as :novita',
    ],
    notes: [
      'Fetch Models on the AI tab lists the vision models available right now, cheapest first, with their price. Model availability and rates change often, and rates differ between backends.',
      'Free Hugging Face accounts include no monthly credit for Inference Providers — an account needs a PRO subscription or purchased credit, and a clip that arrives when the balance is empty waits in the queue instead of being lost. See the pricing page for the current terms.',
      'Clip frames are sent to Hugging Face and to the backend it routes to, the same as for any cloud provider.',
    ],
    link: { href: 'https://huggingface.co/docs/inference-providers', label: 'Inference Providers docs' },
    secondaryLink: { href: 'https://huggingface.co/docs/inference-providers/pricing', kind: 'pricing' },
  },
  {
    key: 'replicate',
    name: 'Replicate',
    tagline:
      "Uses Replicate's official vision models (Gemini, GPT, Claude and more) through its prediction API. Billed to your Replicate account — per token for the official language models.",
    configFields: [
      'Replicate API Token — API token from replicate.com/account/api-tokens',
      'Replicate Model — an official model written owner/name, defaults to openai/gpt-4o-mini',
    ],
    notes: [
      "The add-on reads each model's own input schema to learn what it calls its image, prompt and token-limit inputs, so a model that takes a picture and a prompt works without a release. Models that accept only one image per request are asked once per frame, and the most alarming answer is kept.",
      "Replicate's API carries no prices, so the AI Usage tab estimates cost from the per-token rates on each model's Replicate page (copied into the add-on, so they can drift) and shows tokens only where the model reports them — check your Replicate dashboard for what you've actually spent.",
      'Clip frames are sent to Replicate, and to the model provider behind the model you pick, the same as for any cloud provider.',
    ],
    link: { href: 'https://replicate.com/docs/get-started/python', label: 'Replicate documentation' },
    secondaryLink: { href: 'https://replicate.com/pricing', kind: 'pricing' },
  },
]
</script>

<template>
  <div class="auto-content">
    <h2>AI Providers &amp; Models</h2>
    <PageIntro>
      Eight AI providers are supported for clip analysis — set the AI Provider option in the add-on's Configuration tab
      to one of the values below. Use <strong>Fetch Models</strong> on the AI tab to browse live model availability and
      pricing for the provider you've configured; this page is a reference for choosing between them.
    </PageIntro>

    <div
      style="
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(320px, 100%), 1fr));
        gap: 1rem;
        margin: 1.2rem 0 1.5rem;
      "
    >
      <Card v-for="p in PROVIDERS" :key="p.key">
        <template #title>
          <h3 style="margin: 0; font: inherit; color: inherit; display: flex; align-items: center; gap: 0.5rem">
            {{ p.name }}
            <code style="font-size: 0.72rem; font-weight: 400; color: var(--muted)">{{ p.key }}</code>
          </h3>
        </template>
        <template #content>
          <p style="font-size: 0.85rem; color: var(--text); margin-bottom: 0.6rem; line-height: 1.5">
            {{ p.tagline }}
          </p>
          <ul
            v-if="p.configFields.length"
            style="font-size: 0.8rem; color: var(--muted); margin: 0 0 0.6rem 1.1rem; line-height: 1.6"
          >
            <li v-for="field in p.configFields" :key="field">{{ field }}</li>
          </ul>
          <p
            v-for="note in p.notes"
            :key="note"
            style="font-size: 0.78rem; color: var(--muted); margin-bottom: 0.6rem; line-height: 1.5"
          >
            {{ note }}
          </p>
          <div style="display: flex; gap: 0.5rem; flex-wrap: wrap">
            <Button
              as="a"
              :href="p.link.href"
              target="_blank"
              rel="noopener"
              size="small"
              severity="secondary"
              outlined
            >
              ↗ {{ p.link.label }}
            </Button>
            <Button
              as="a"
              :href="p.secondaryLink.href"
              target="_blank"
              rel="noopener"
              size="small"
              severity="secondary"
              outlined
            >
              {{ p.secondaryLink.kind === 'pricing' ? '💲 Pricing' : '📖 Documentation' }}
            </Button>
          </div>
        </template>
      </Card>
    </div>

    <h3 style="margin-bottom: 0.75rem">🪜 Two-tier escalation (any provider)</h3>
    <p style="font-size: 0.85rem; color: var(--muted); line-height: 1.55; max-width: 70ch">
      Most motion clips are not suspicious, so paying for a strong model on every clip is wasted spend or wasted time.
      When the AI Escalation Provider option is set, every clip is first analyzed with the normally configured AI
      Provider/model (tier 1). Only clips tier 1 flags as suspicious are re-analyzed by the escalation provider (tier 2)
      for a closer second opinion, and the tier-2 verdict — not tier 1's — is what gets recorded and alerted on. Tier 2
      can be any provider, including a different one than tier 1 — e.g. a fast OpenAI model escalating to Moondream
      Cloud or Claude for a closer second look. Track tier-1 vs. escalation token usage and cost separately on the
      <strong>AI Usage</strong> tab.
    </p>

    <h3 style="margin-bottom: 0.75rem">🧭 Computer-vision pipeline &amp; face recognition (hardware note)</h3>
    <p style="font-size: 0.85rem; color: var(--muted); line-height: 1.55; max-width: 70ch">
      The optional enhanced-detection pipeline (object detection/tracking, depth estimation, contact segmentation — the
      Enable Enhanced Detection &amp; Tracking option), local face recognition (the Enable Local Face Recognition
      option) and sound classification (the Enable Audio Analysis option) all require a CPU with ARMv8.1+ LSE atomic
      instructions on 64-bit ARM hosts — present on Raspberry Pi 5 (Cortex-A76) and newer, absent on Raspberry Pi 4 and
      older (Cortex-A72). Every x86_64/amd64 host is fully supported regardless of CPU age. This is detected
      automatically at startup; on unsupported hardware the pipeline reports itself unavailable rather than crashing,
      and the Biometrics tab and Library's "Recognized" filter are hidden automatically rather than shown
      non-functional.
    </p>
    <p style="font-size: 0.85rem; color: var(--muted); line-height: 1.55; max-width: 70ch; margin-top: 0.75rem">
      Hardware that cannot run these models can send the object-detection stage to Hugging Face instead — set the Object
      Detection Backend option to <code>huggingface</code>. That uploads the sampled clip frames to Hugging Face for
      detection; face recognition, enrolled photos, face data and sound classification always stay on this device.
      Hugging Face's serverless inference offers no depth-estimation model and no box-prompted segmentation model, so
      those two stages are not run in that mode.
    </p>
  </div>
</template>
