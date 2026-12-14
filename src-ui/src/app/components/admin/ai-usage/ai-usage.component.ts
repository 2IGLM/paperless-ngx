import { CommonModule } from '@angular/common'
import { Component, OnInit, computed, inject, signal } from '@angular/core'
import { NgbTooltipModule } from '@ng-bootstrap/ng-bootstrap'
import { takeUntil } from 'rxjs'
import {
  AIRecentError,
  AITelemetry,
  AITelemetrySeriesPoint,
  AITelemetryService,
} from 'src/app/services/rest/ai-telemetry.service'
import { PageHeaderComponent } from '../../common/page-header/page-header.component'
import { LoadingComponentWithPermissions } from '../../loading-component/loading.component'

@Component({
  selector: 'pngx-ai-usage',
  templateUrl: './ai-usage.component.html',
  styleUrls: ['./ai-usage.component.scss'],
  imports: [CommonModule, NgbTooltipModule, PageHeaderComponent],
})
export class AiUsageComponent
  extends LoadingComponentWithPermissions
  implements OnInit
{
  private telemetryService = inject(AITelemetryService)

  readonly period = signal<'all' | 'day' | 'week' | 'month'>('all')

  readonly interval = signal<'day' | 'week'>('day')

  readonly telemetry = signal<AITelemetry>(null)

  readonly recentErrors = signal<AIRecentError[]>([])

  readonly errorsExpanded = signal(false)

  readonly callerLabels: Record<string, string> = {
    classification_ui: 'Document suggestions (UI)',
    classification_workflow: 'Workflow AI suggestions',
    chat: 'Document chat',
    connection_test: 'Connection test',
  }

  ngOnInit(): void {
    this.load()
    this.loadErrors()
  }

  toggleErrors(): void {
    this.errorsExpanded.update((expanded) => !expanded)
    if (this.errorsExpanded()) {
      this.loadErrors()
    }
  }

  private loadErrors(): void {
    this.telemetryService
      .getErrors()
      .pipe(takeUntil(this.unsubscribeNotifier))
      .subscribe({
        next: (result) => this.recentErrors.set(result.errors ?? []),
        error: () => this.recentErrors.set([]),
      })
  }

  setPeriod(period: 'all' | 'day' | 'week' | 'month'): void {
    this.period.set(period)
    this.load()
  }

  setInterval(interval: 'day' | 'week'): void {
    this.interval.set(interval)
    this.load()
  }

  barWidth(value: number | null, max: number): string {
    if (!value || !max) {
      return '0%'
    }
    return `${Math.round((value / max) * 100)}%`
  }

  get seriesMaxTokens(): number {
    const series = this.telemetry()?.series ?? []
    return Math.max(
      1,
      ...series.map((p) =>
        Math.max(p.prompt_tokens ?? 0, p.completion_tokens ?? 0)
      )
    )
  }

  readonly seriesMidTokens = computed(() =>
    Math.round(this.seriesMaxTokens / 2)
  )

  readonly peakTokens = computed(() => {
    const series = this.telemetry()?.series ?? []
    return Math.max(
      0,
      ...series.map((p) =>
        Math.max(p.prompt_tokens ?? 0, p.completion_tokens ?? 0)
      )
    )
  })

  colMax(point: AITelemetrySeriesPoint): number {
    return Math.max(point.prompt_tokens ?? 0, point.completion_tokens ?? 0)
  }

  private load(): void {
    this.loading.set(true)
    this.telemetryService
      .get(this.period(), this.interval())
      .pipe(takeUntil(this.unsubscribeNotifier))
      .subscribe({
        next: (result) => {
          this.telemetry.set(result)
          this.loading.set(false)
        },
        error: () => {
          this.telemetry.set(null)
          this.loading.set(false)
        },
      })
  }
}
