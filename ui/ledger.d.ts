export {}
declare global {
  interface SpeedSample {
    ttft_ms?: number | null; tokens_per_second?: number | null; estimated?: boolean; live?: boolean
  }
  interface Window {
    LedgerSpeed: {
      format: (sample?: SpeedSample | null) => {latency:string; speed:string; text:string}
      current: (target:any) => SpeedSample | null | undefined
    }
    ledger: {
      getState: () => any
      getView: () => string
      planIds: () => string[]
      api: (path: string, body?: unknown) => Promise<any>
      refresh: () => Promise<void>
      toast: (message: string, error?: boolean) => void
      getTimeline: () => any
      selectTimeline: (provider: string, target?: string) => void
      colorFor: (name: string) => string
      filterResults: (value: string) => void
    }
  }
}
