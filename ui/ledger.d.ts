export {}
declare global {
  interface Window {
    ledger: {
      getState: () => any
      getView: () => string
      planIds: () => string[]
      api: (path: string, body?: unknown) => Promise<any>
      refresh: () => Promise<void>
      toast: (message: string, error?: boolean) => void
      getTimeline: () => any
      selectTimeline: (provider: string) => void
      colorFor: (name: string) => string
      filterResults: (value: string) => void
    }
  }
}
