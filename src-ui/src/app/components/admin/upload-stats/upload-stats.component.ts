import { CommonModule } from '@angular/common'
import { Component, OnInit, inject, signal } from '@angular/core'
import { takeUntil } from 'rxjs'
import {
  UploadStats,
  UploadStatsService,
} from 'src/app/services/rest/upload-stats.service'
import { PageHeaderComponent } from '../../common/page-header/page-header.component'
import { LoadingComponentWithPermissions } from '../../loading-component/loading.component'

@Component({
  selector: 'pngx-upload-stats',
  templateUrl: './upload-stats.component.html',
  styleUrls: ['./upload-stats.component.scss'],
  imports: [CommonModule, PageHeaderComponent],
})
export class UploadStatsComponent
  extends LoadingComponentWithPermissions
  implements OnInit
{
  private uploadStatsService = inject(UploadStatsService)

  readonly period = signal<'all' | 'day' | 'week' | 'month'>('all')

  readonly interval = signal<'day' | 'week' | 'month'>('month')

  readonly stats = signal<UploadStats>(null)

  ngOnInit(): void {
    this.load()
  }

  setPeriod(period: 'all' | 'day' | 'week' | 'month'): void {
    this.period.set(period)
    this.load()
  }

  setInterval(interval: 'day' | 'week' | 'month'): void {
    this.interval.set(interval)
    this.load()
  }

  barWidth(value: number, max: number): string {
    if (!value || !max) {
      return '0%'
    }
    return `${Math.round((value / max) * 100)}%`
  }

  get seriesMaxCount(): number {
    const series = this.stats()?.series ?? []
    return Math.max(1, ...series.map((p) => p.count))
  }

  formatBytes(bytes: number): string {
    if (!bytes) {
      return '0 B'
    }
    const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB']
    let value = bytes
    let unit = 0
    while (value >= 1024 && unit < units.length - 1) {
      value /= 1024
      unit++
    }
    return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`
  }

  private load(): void {
    this.loading.set(true)
    this.uploadStatsService
      .get(this.period(), this.interval())
      .pipe(takeUntil(this.unsubscribeNotifier))
      .subscribe({
        next: (result) => {
          this.stats.set(result)
          this.loading.set(false)
        },
        error: () => {
          this.stats.set(null)
          this.loading.set(false)
        },
      })
  }
}
