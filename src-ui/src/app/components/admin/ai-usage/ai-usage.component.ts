import { CommonModule } from '@angular/common'
import { Component, OnInit, inject, signal } from '@angular/core'
import { NgbTooltipModule } from '@ng-bootstrap/ng-bootstrap'
import { takeUntil } from 'rxjs'
import {
  AITelemetry,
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

  readonly callerLabels: Record<string, string> = {
    classification_ui: 'Document suggestions (UI)',
    classification_workflow: 'Workflow AI suggestions',
    chat: 'Document chat',
    connection_test: 'Connection test',
  }

  ngOnInit(): void {
    this.load()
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
        Math.max(p.prompt_tokens ?? 0, p.completion_tokens ?? 0),
      ),
    )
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