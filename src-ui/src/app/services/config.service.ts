import { HttpClient } from '@angular/common/http'
import { Injectable, inject } from '@angular/core'
import { Observable, first, map } from 'rxjs'
import { environment } from 'src/environments/environment'
import { PaperlessConfig } from '../data/paperless-config'

export interface LLMConnectionTestResult {
  success: boolean
  message: string
}

@Injectable({
  providedIn: 'root',
})
export class ConfigService {
  protected http = inject(HttpClient)

  protected baseUrl: string = environment.apiBaseUrl + 'config/'

  getConfig(): Observable<PaperlessConfig> {
    return this.http.get<[PaperlessConfig]>(this.baseUrl).pipe(
      first(),
      map((configs) => configs[0])
    )
  }

  saveConfig(config: PaperlessConfig): Observable<PaperlessConfig> {
    // dont pass string
    if (typeof config.app_logo === 'string') delete config.app_logo
    return this.http
      .patch<PaperlessConfig>(`${this.baseUrl}${config.id}/`, config)
      .pipe(first())
  }

  testLLMConnection(config: {
    llm_backend: string
    llm_model?: string
    llm_api_key?: string
    llm_endpoint?: string
    llm_request_timeout?: number
    llm_temperature?: number | null
    llm_extra_params?: object | null
    deep?: boolean
  }): Observable<LLMConnectionTestResult> {
    return this.http
      .post<LLMConnectionTestResult>(`${this.baseUrl}test-connection/`, config)
      .pipe(first())
  }

  testEmbeddingConnection(config: {
    llm_embedding_backend: string
    llm_embedding_model?: string
    llm_embedding_api_key?: string
    llm_embedding_endpoint?: string
    llm_request_timeout?: number
    deep?: boolean
  }): Observable<LLMConnectionTestResult> {
    return this.http
      .post<LLMConnectionTestResult>(
        `${this.baseUrl}test-embedding-connection/`,
        config
      )
      .pipe(first())
  }

  listLLMModels(
    kind: 'llm' | 'embedding' = 'llm',
    overrides: Record<string, string | number> = {}
  ): Observable<{
    models: string[]
    message?: string
  }> {
    return this.http
      .post<{ models: string[]; message?: string }>(
        `${this.baseUrl}list-models/`,
        { kind, ...overrides }
      )
      .pipe(first())
  }

  uploadFile(
    file: File,
    configID: number,
    configKey: string
  ): Observable<PaperlessConfig> {
    let formData = new FormData()
    formData.append(configKey, file, file.name)
    return this.http
      .patch<PaperlessConfig>(`${this.baseUrl}${configID}/`, formData)
      .pipe(first())
  }
}
