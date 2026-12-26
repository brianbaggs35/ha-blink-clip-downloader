<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import Button from 'primevue/button'
import InputOtp from 'primevue/inputotp'
import InputText from 'primevue/inputtext'
import { useAuthStore } from '../../stores/auth'

const CODE_LENGTH = 6
// Keys InputOtp moves between the boxes with.
const ARROW_KEYS = new Set(['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'])

const auth = useAuthStore()
const code = ref('')

// The autofill token for a one-time passcode: it is what makes iOS/Android
// offer the code straight from the SMS or email, and stops a password
// manager filling the Blink account password into a six-digit box.
//
// Bound rather than written as a literal attribute because static HTML
// analysis sees `<InputText>`, not the `<input>` PrimeVue actually renders,
// and flags a valid autocomplete token on a tag it does not recognise as a
// form control. The behaviour is unchanged and pinned by
// TwoFAOverlay.spec.ts's "reaches the real input element" test.
const OTP_AUTOCOMPLETE = 'one-time-code'

const boxGroup = ref<HTMLFieldSetElement>()

const boxes = () => Array.from(boxGroup.value!.querySelectorAll('input'))
const focusBox = (index: number) => boxes()[Math.min(index, CODE_LENGTH - 1)]?.focus()
const digitsOf = (text: string) => text.replace(/\D/g, '')

// Shows the code with one digit in each box, whatever a box held before.
function fillCode(value: string, focusAt: number) {
  code.value = digitsOf(value).slice(0, CODE_LENGTH)
  boxes().forEach((box, i) => (box.value = code.value[i] ?? ''))
  focusBox(focusAt)
}

// InputOtp's own deleting moves to the box before the one just emptied, so
// correcting the last digit would overwrite the one next to it. Instead the
// cursor stays where the digit was, in front of whatever moved into that box.
function removeDigit(at: number) {
  fillCode(code.value.slice(0, at) + code.value.slice(at + 1), at)
  boxes()[at]?.setSelectionRange(0, 0)
}

// Everything typed, suggested or deleted comes through here, ahead of
// InputOtp's own handler (capture phase), which the event then never reaches.
// That one expects a single typed digit: it shifts a phone's suggested code
// about and only moves on for some keyboards' kinds of typing.
function onBoxInput(event: Event) {
  event.stopPropagation()
  const box = event.target as HTMLInputElement
  const index = boxes().indexOf(box)
  const digits = digitsOf(box.value)
  if (!box.value) {
    removeDigit(index)
  } else if (!digits) {
    // A letter or symbol from a keyboard whose keys can't be refused.
    box.value = code.value[index] ?? ''
    box.select()
  } else if (digits.length >= CODE_LENGTH) {
    // A suggested or autofilled code arrives whole, in whichever box has focus.
    fillCode(digits, CODE_LENGTH - 1)
  } else {
    // A digit typed past the first empty box goes into that one.
    const at = Math.min(index, code.value.length)
    const old = code.value[at]
    // Typed in front of the digit already there, the cursor follows the new one.
    const before = digits.length > 1 && !!old && digits.endsWith(old)
    fillCode(code.value.slice(0, at) + digits + code.value.slice(at + 1), at + digits.length - (before ? 1 : 0))
  }
}

// InputOtp refuses a pasted "123 456" and keeps the space in " 123456".
function onPaste(event: ClipboardEvent) {
  event.preventDefault()
  event.stopPropagation()
  const digits = digitsOf(event.clipboardData?.getData('text') ?? '')
  if (digits) fillCode(digits, digits.length)
}

function onKeydown(event: KeyboardEvent) {
  const box = event.target as HTMLInputElement
  if (event.key === 'Enter') submit()
  // In an empty box there is nothing for the key to delete, so take the last digit.
  if (event.key === 'Backspace' && !box.value && code.value) {
    event.preventDefault()
    removeDigit(code.value.length - 1)
  }
  // InputOtp blocks every named key too, Delete and F5 among them.
  if (event.key.length > 1 && !ARROW_KEYS.has(event.key)) event.stopPropagation()
}

watch(
  () => auth.needsTwoFA,
  (needs, wasNeeding) => {
    if (needs && !wasNeeding) {
      code.value = ''
      void nextTick(() => focusBox(0))
    }
  },
)

// Once the store clears the message after a failed attempt, or a new code
// has been sent, refocus so the user can type without reaching for the mouse.
watch(
  () => auth.twoFASubmitting,
  (submitting, wasSubmitting) => {
    if (!submitting && wasSubmitting && auth.needsTwoFA) {
      code.value = ''
      void nextTick(() => focusBox(0))
    }
  },
)

function submit() {
  if (!auth.twoFASubmitting) void auth.submitTwoFA(code.value)
}
</script>

<template>
  <div class="modal-bg" :class="{ open: auth.needsTwoFA }" style="z-index: 200">
    <div class="modal" style="max-width: 480px">
      <div class="modal-body" style="padding: 1.8rem 1.6rem">
        <div class="modal-title two-fa-title" style="font-size: 1.08rem; margin-bottom: 0.5rem">
          🔐 Two-Factor Authentication
        </div>
        <p style="color: var(--muted); font-size: 0.86rem; line-height: 1.55; margin-bottom: 1.2rem">
          Blink has sent a verification code to your registered email address or phone. Enter it below to complete
          sign-in.
        </p>
        <fieldset
          ref="boxGroup"
          class="two-fa-boxes"
          @input.capture="onBoxInput"
          @paste.capture="onPaste"
          @keydown.capture="onKeydown"
        >
          <legend class="sr-only">Verification code</legend>
          <InputOtp :model-value="code" :length="CODE_LENGTH" integer-only>
            <template #default="{ events, index }">
              <InputText
                :id="index === 1 ? 'two-fa-code' : undefined"
                class="two-fa-box"
                :value="code[index - 1] ?? ''"
                type="text"
                inputmode="numeric"
                pattern="[0-9]*"
                :autocomplete="OTP_AUTOCOMPLETE"
                :aria-label="`Digit ${index} of ${CODE_LENGTH}`"
                v-on="events"
                @click="($event.target as HTMLInputElement).select()"
              />
            </template>
          </InputOtp>
        </fieldset>
        <Button class="two-fa-verify" :disabled="auth.twoFASubmitting" @click="submit">
          {{
            auth.twoFAPhase === 'verifying'
              ? '⏳ Verifying…'
              : auth.twoFAPhase === 'submitted'
                ? '✓ Submitted'
                : 'Verify'
          }}
        </Button>
        <div
          style="margin-top: 0.75rem; font-size: 0.83rem; min-height: 1.3rem; line-height: 1.4"
          :style="{ color: auth.twoFAMessageIsError ? 'var(--danger)' : 'var(--muted)' }"
        >
          {{ auth.twoFAMessage }}
        </div>
        <Button
          class="two-fa-new-code"
          severity="secondary"
          outlined
          style="font-size: 0.86rem; padding: 0.45rem 0.9rem; margin-top: 0.4rem"
          :disabled="auth.twoFASubmitting"
          @click="auth.requestNewCode()"
        >
          Send a new code
        </Button>
        <p style="color: var(--muted); font-size: 0.76rem; margin-top: 1rem; line-height: 1.45">
          Code not arriving or expired? Check your spam folder, or send a new one. If nobody answers, one more code is
          sent after 10 minutes and another an hour later, then none until you ask.
        </p>
      </div>
    </div>
  </div>
</template>
