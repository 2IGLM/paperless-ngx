import { provideHttpClient } from '@angular/common/http'
import { provideHttpClientTesting } from '@angular/common/http/testing'
import { ComponentFixture, TestBed } from '@angular/core/testing'
import { of } from 'rxjs'
import {
  UploadStats,
  UploadStatsService,
} from 'src/app/services/rest/upload-stats.service'
import { UploadStatsComponent } from './upload-stats.component'

const STATS: UploadStats = {
  summary: {
    count: 7,
    total_size: 2048,
    sized_count: 6,
  },
  series: [
    { date: '2026-12-01', count: 3 },
    { date: '2026-12-02', count: 4 },
  ],
}

describe('UploadStatsComponent', () => {
  let component: UploadStatsComponent
  let fixture: ComponentFixture<UploadStatsComponent>
  let uploadStatsService: UploadStatsService

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [UploadStatsComponent],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    }).compileComponents()

    uploadStatsService = TestBed.inject(UploadStatsService)
    jest.spyOn(uploadStatsService, 'get').mockReturnValue(of(STATS))

    fixture = TestBed.createComponent(UploadStatsComponent)
    component = fixture.componentInstance
    fixture.detectChanges()
  })

  it('should create', () => {
    expect(component).toBeTruthy()
  })

  it('should load stats on init', () => {
    expect(uploadStatsService.get).toHaveBeenCalledWith('all', 'month')
    expect(component.stats()).toEqual(STATS)
  })

  it('should reload with the selected period', () => {
    component.setPeriod('week')
    expect(component.period()).toBe('week')
    expect(uploadStatsService.get).toHaveBeenCalledWith('week', 'month')
  })

  it('should reload with the selected interval', () => {
    component.setInterval('week')
    expect(component.interval()).toBe('week')
    expect(uploadStatsService.get).toHaveBeenCalledWith('all', 'week')
  })

  it('should compute series max count', () => {
    expect(component.seriesMaxCount).toBe(4)
  })

  it('should compute bar widths relative to the max', () => {
    expect(component.barWidth(50, 100)).toBe('50%')
    expect(component.barWidth(0, 100)).toBe('0%')
    expect(component.barWidth(10, 0)).toBe('0%')
  })

  it('should format bytes', () => {
    expect(component.formatBytes(0)).toBe('0 B')
    expect(component.formatBytes(512)).toBe('512 B')
    expect(component.formatBytes(2048)).toBe('2.0 KiB')
    expect(component.formatBytes(5 * 1024 * 1024)).toBe('5.0 MiB')
  })
})
