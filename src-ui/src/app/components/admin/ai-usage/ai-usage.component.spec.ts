import { provideHttpClient } from '@angular/common/http'
import { provideHttpClientTesting } from '@angular/common/http/testing'
import { ComponentFixture, TestBed } from '@angular/core/testing'
import { of } from 'rxjs'
import {
  AITelemetry,
  AITelemetryService,
} from 'src/app/services/rest/ai-telemetry.service'
import { AiUsageComponent } from './ai-usage.component'

const TELEMETRY: AITelemetry = {
  summary: {
    count: 5,
    success_count: 4,
    error_count: 1,
    avg_duration_ms: 1200,
    min_duration_ms: 800,
    max_duration_ms: 2000,
    avg_prompt_tokens: 100,
    min_prompt_tokens: 50,
    max_prompt_tokens: 200,
    avg_completion_tokens: 40,
    min_completion_tokens: 10,
    max_completion_tokens: 80,
  },
  by_caller: [
    {
      caller: 'classification_ui',
      count: 5,
      success_count: 4,
      error_count: 1,
      avg_duration_ms: 1200,
      min_duration_ms: 800,
      max_duration_ms: 2000,
      avg_prompt_tokens: 100,
      min_prompt_tokens: 50,
      max_prompt_tokens: 200,
      avg_completion_tokens: 40,
      min_completion_tokens: 10,
      max_completion_tokens: 80,
    },
  ],
  series: [
    {
      date: '2026-01-01',
      count: 5,
      success_count: 4,
      avg_duration_ms: 1200,
      prompt_tokens: 500,
      completion_tokens: 200,
    },
  ],
  retention_days: 120,
}

describe('AiUsageComponent', () => {
  let component: AiUsageComponent
  let fixture: ComponentFixture<AiUsageComponent>
  let telemetryService: AITelemetryService

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AiUsageComponent],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    }).compileComponents()

    telemetryService = TestBed.inject(AITelemetryService)
    jest.spyOn(telemetryService, 'get').mockReturnValue(of(TELEMETRY))

    fixture = TestBed.createComponent(AiUsageComponent)
    component = fixture.componentInstance
    fixture.detectChanges()
  })

  it('should create', () => {
    expect(component).toBeTruthy()
  })

  it('should load telemetry on init', () => {
    expect(telemetryService.get).toHaveBeenCalledWith('all', 'day')
    expect(component.telemetry()).toEqual(TELEMETRY)
  })

  it('should reload with the selected period', () => {
    component.setPeriod('week')
    expect(component.period()).toBe('week')
    expect(telemetryService.get).toHaveBeenCalledWith('week', 'day')
  })

  it('should reload with the selected interval', () => {
    component.setInterval('week')
    expect(component.interval()).toBe('week')
    expect(telemetryService.get).toHaveBeenCalledWith('all', 'week')
  })

  it('should compute bar widths relative to the max', () => {
    expect(component.barWidth(50, 100)).toBe('50%')
    expect(component.barWidth(null, 100)).toBe('0%')
    expect(component.barWidth(100, 0)).toBe('0%')
  })
})
