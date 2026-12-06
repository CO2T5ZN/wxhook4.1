import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api, errorMessage } from '@renderer/api'
import { contactOptions, type ContactOption } from '@renderer/display'

const TTL_MS = 60000

/**
 * 联系人和群的列表（白 / 黑名单的 chips、选择联系人弹窗共用）。
 * 读的是本地解密库，需要密钥：读不到时 error 里是原因，名字一律退回 wxid。
 */
export const useContactsStore = defineStore('contacts', () => {
  const options = ref<ContactOption[]>([])
  const loading = ref(false)
  const error = ref('')
  let loadedAt = 0
  let inFlight: Promise<void> | null = null

  /** force：不管多久以前读过都重新读 */
  function load(force = false): Promise<void> {
    if (inFlight) return inFlight
    if (!force && loadedAt && Date.now() - loadedAt < TTL_MS) return Promise.resolve()
    inFlight = (async () => {
      loading.value = true
      try {
        const [people, rooms] = await Promise.all([api.contacts(), api.chatrooms()])
        options.value = contactOptions(people.contacts, rooms.chatrooms)
        error.value = ''
      } catch (e) {
        error.value = errorMessage(e)
      } finally {
        loading.value = false
        loadedAt = Date.now()
        inFlight = null
      }
    })()
    return inFlight
  }

  const names = computed(() => new Map(options.value.map((option) => [option.id, option.name])))

  /** wxid → 显示名；名单里有但联系人库读不到的，原样显示 wxid */
  function name(id: string): string {
    return names.value.get(id) ?? id
  }

  return { options, loading, error, load, name }
})
