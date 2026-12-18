import { HttpClient, HttpParams } from '@angular/common/http'
import { Injectable, inject } from '@angular/core'
import { Observable } from 'rxjs'
import { environment } from 'src/environments/environment'

export interface UploadStatsSummary {
  count: number
  total_size: number
  sized_count: number
}

export interface UploadStatsSeriesPoint {
  date: string
  count: number
}

export interface UploadStats {
  summary: UploadStatsSummary
  series: UploadStatsSeriesPoint[]
}

@Injectable({
  providedIn: 'root',
})
export class UploadStatsService {
  private http = inject(HttpClient)

  get(period: string, interval: string): Observable<UploadStats> {
    const params = new HttpParams()
      .set('period', period)
      .set('interval', interval)
    return this.http.get<UploadStats>(
      `${environment.apiBaseUrl}upload_stats/`,
      {
        params,
      }
    )
  }
}
