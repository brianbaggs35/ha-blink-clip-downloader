import { apiGet } from './client'
import type { ChannelDelivery, NotificationChannel } from './types'

export function getNotificationStatus(): Promise<{ channels: Partial<Record<NotificationChannel, ChannelDelivery>> }> {
  return apiGet('/api/notifications/status')
}
