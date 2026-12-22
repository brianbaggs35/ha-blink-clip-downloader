<script setup lang="ts">
import { computed } from 'vue'
import Message from 'primevue/message'
import type { ChannelDelivery } from '../../api/types'

const props = defineProps<{ delivery?: ChannelDelivery }>()

const when = (iso: string) => new Date(iso).toLocaleString()

const recovered = computed(() => {
  const d = props.delivery
  return !!d && d.last_delivered_at > d.last_error_at
})
</script>

<template>
  <Message v-if="delivery?.pending" class="delivery-status" severity="info" :closable="false" size="small">
    {{ delivery.pending === 1 ? '1 alert is' : `${delivery.pending} alerts are` }} waiting to be sent.
  </Message>
  <Message
    v-if="delivery?.last_error"
    class="delivery-status"
    :severity="recovered ? 'secondary' : 'warn'"
    :closable="false"
    size="small"
  >
    Last problem with a real alert ({{ when(delivery.last_error_at) }}): {{ delivery.last_error }}.
    <template v-if="recovered">Alerts have been delivered since.</template>
  </Message>
</template>

<style scoped>
.delivery-status {
  margin: 0.6rem 0;
}
</style>
