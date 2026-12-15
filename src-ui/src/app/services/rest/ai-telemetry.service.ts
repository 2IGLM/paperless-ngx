import { HttpClient, HttpParams } from '@angular/common/http'
import { Injectable, inject } from '@angular/core'
import { Observable } from 'rxjs'
import { environment } from 'src/environments/environment'

export interface AITelemetryStats {
  count: number
  success_count: number
  error_count: number
  avg_duration_ms: number | null
  min_duration_ms: number | null
  max_duration_ms: number | null
  avg_prompt_tokens: number | null
  min_prompt_tokens: number | null
  max_prompt_tokens: number | null
  sum_prompt_tokens: number | null
  avg_completion_tokens: number | null
  min_completion_tokens: number | null
  max_completion_tokens: number | null
  sum_completion_tokens: number | null
}

export interface AITelemetryByCaller extends AITelemetryStats {
  caller: string
}

export interface AITelemetrySeriesPoint {
  date: string
  count: number
  success_count: number
  avg_duration_ms: number | null
  prompt_tokens: number | null
  completion_tokens: number | null
}

export interface AITelemetry {
  summary: AITelemetryStats
  by_caller: AITelemetryByCaller[]
  series: AITelemetrySeriesPoint[]
  retention_days: number
}

export interface AIRecentError {
  timestamp: string
  caller: string
  backend: string
  model: string
  http_status: number | null
  error_type: string
  error_message: string
}

@Injectable({
  providedIn: 'root',
})
export class AITelemetryService {
  private http = inject(HttpClient)

  get(period: string, interval: string): Observable<AITelemetry> {
    const params = new HttpParams()
      .set('period', period)
      .set('interval', interval)
    return this.http.get<AITelemetry>(
      `${environment.apiBaseUrl}ai/telemetry/`,
      {
        params,
      }
    )
  }

  getErrors(): Observable<{ errors: AIRecentError[] }> {
    return this.http.get<{ errors: AIRecentError[] }>(
      `${environment.apiBaseUrl}ai/telemetry/errors/`
    )
  }
}
