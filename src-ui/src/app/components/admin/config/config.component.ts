import { AsyncPipe } from '@angular/common'
import {
  Component,
  OnDestroy,
  OnInit,
  WritableSignal,
  inject,
  signal,
} from '@angular/core'
import {
  AbstractControl,
  FormControl,
  FormGroup,
  FormsModule,
  ReactiveFormsModule,
} from '@angular/forms'
import { NgbDropdownModule, NgbNavModule } from '@ng-bootstrap/ng-bootstrap'
import { DirtyComponent, dirtyCheck } from '@ngneat/dirty-check-forms'
import {
  BehaviorSubject,
  Observable,
  Subscription,
  first,
  takeUntil,
} from 'rxjs'
import { BootstrapIconComponent } from 'src/app/components/common/bootstrap-icon/bootstrap-icon.component'
import {
  ConfigCategory,
  ConfigOption,
  ConfigOptionType,
  PaperlessConfig,
  PaperlessConfigOptions,
} from 'src/app/data/paperless-config'
import { ConfigService } from 'src/app/services/config.service'
import { SettingsService } from 'src/app/services/settings.service'
import { ToastService } from 'src/app/services/toast.service'
import { FileComponent } from '../../common/input/file/file.component'
import { NumberComponent } from '../../common/input/number/number.component'
import { PasswordComponent } from '../../common/input/password/password.component'
import { SelectComponent } from '../../common/input/select/select.component'
import { SwitchComponent } from '../../common/input/switch/switch.component'
import { TextComponent } from '../../common/input/text/text.component'
import { PageHeaderComponent } from '../../common/page-header/page-header.component'
import { LoadingComponentWithPermissions } from '../../loading-component/loading.component'

@Component({
  selector: 'pngx-config',
  templateUrl: './config.component.html',
  styleUrl: './config.component.scss',
  imports: [
    PageHeaderComponent,
    SelectComponent,
    SwitchComponent,
    TextComponent,
    NumberComponent,
    FileComponent,
    PasswordComponent,
    AsyncPipe,
    NgbNavModule,
    NgbDropdownModule,
    FormsModule,
    ReactiveFormsModule,
    BootstrapIconComponent,
  ],
})
export class ConfigComponent
  extends LoadingComponentWithPermissions
  implements OnInit, OnDestroy, DirtyComponent
{
  private configService = inject(ConfigService)
  private toastService = inject(ToastService)
  private settingsService = inject(SettingsService)

  public readonly ConfigOptionType = ConfigOptionType

  // generated dynamically
  public configForm = new FormGroup({})

  public errors = {}
  public externallyConfiguredVariables = new Set<string>()
  public readonly testingLLMConnection = signal(false)
  public readonly testingEmbeddingConnection = signal(false)
  public readonly llmModels = signal<string[]>([])
  public readonly llmEmbeddingModels = signal<string[]>([])
  public readonly llmModelsError = signal<string | null>(null)
  public readonly llmEmbeddingModelsError = signal<string | null>(null)
  public readonly llmModelsLoaded = signal(false)
  public readonly llmEmbeddingModelsLoaded = signal(false)
  public readonly loadingLLMModels = signal(false)
  public readonly loadingLLMEmbeddingModels = signal(false)

  public readonly ConfigCategory = ConfigCategory

  get optionCategories(): string[] {
    return Object.values(ConfigCategory)
  }

  getCategorySections(category: string): string[] {
    return [
      ...new Set(
        PaperlessConfigOptions.filter((o) => o.category === category).map(
          (o) => o.section ?? null // null means no section
        )
      ),
    ]
  }

  getCategoryOptions(category: string, section: string = null): ConfigOption[] {
    return PaperlessConfigOptions.filter(
      (o) => o.category === category && (o.section ?? null) === section
    )
  }

  initialConfig: PaperlessConfig
  store: BehaviorSubject<any>
  storeSub: Subscription
  isDirty$: Observable<boolean>

  constructor() {
    super()
    this.configForm.addControl('id', new FormControl())
    PaperlessConfigOptions.forEach((option) => {
      this.configForm.addControl(option.key, new FormControl())
    })
  }

  ngOnInit(): void {
    this.configService
      .getConfig()
      .pipe(takeUntil(this.unsubscribeNotifier))
      .subscribe({
        next: (config) => {
          this.loading.set(false)
          this.initialize(config)
        },
        error: (e) => {
          this.loading.set(false)
          this.toastService.showError($localize`Error retrieving config`, e)
        },
      })

    // validate JSON inputs
    PaperlessConfigOptions.filter(
      (o) => o.type === ConfigOptionType.JSON
    ).forEach((option) => {
      this.configForm
        .get(option.key)
        .addValidators((control: AbstractControl) => {
          if (!control.value || control.value.toString().length === 0)
            return null
          try {
            JSON.parse(control.value)
          } catch (e) {
            return [
              {
                user_args: e,
              },
            ]
          }
          return null
        })
      this.configForm.get(option.key).statusChanges.subscribe((status) => {
        this.errors[option.key] =
          status === 'INVALID' ? $localize`Invalid JSON` : null
      })
      this.configForm.get(option.key).updateValueAndValidity()
    })
  }

  ngOnDestroy(): void {
    this.unsubscribeNotifier.next(true)
    this.unsubscribeNotifier.complete()
  }

  private initialize(config: PaperlessConfig) {
    this.externallyConfiguredVariables = new Set(
      config.externally_configured_variables ?? []
    )
    if (!this.store) {
      this.store = new BehaviorSubject(config)

      this.store
        .asObservable()
        .pipe(takeUntil(this.unsubscribeNotifier))
        .subscribe((state) => {
          this.configForm.patchValue(state, { emitEvent: false })
        })

      this.isDirty$ = dirtyCheck(this.configForm, this.store.asObservable(), {
        excludeKeys: ['externally_configured_variables'],
      })
    }
    this.configForm.patchValue(config)

    this.initialConfig = config
  }

  getDocsUrl(key: string) {
    return `https://docs.paperless-ngx.com/configuration/#${key}`
  }

  public saveConfig() {
    this.loading.set(true)
    this.configService
      .saveConfig(this.configForm.value as PaperlessConfig)
      .pipe(takeUntil(this.unsubscribeNotifier), first())
      .subscribe({
        next: (config) => {
          this.loading.set(false)
          this.initialize(config)
          this.store.next(config)
          this.settingsService.initializeSettings().subscribe()
          this.toastService.showSuccess($localize`Configuration updated`)
        },
        error: (e) => {
          this.loading.set(false)
          this.toastService.showError(
            $localize`An error occurred updating configuration`,
            e
          )
        },
      })
  }

  public discardChanges() {
    this.configForm.reset(this.initialConfig)
  }

  public uploadFile(file: File, key: string) {
    this.loading.set(true)
    this.configService
      .uploadFile(file, this.configForm.value['id'], key)
      .pipe(takeUntil(this.unsubscribeNotifier), first())
      .subscribe({
        next: (config) => {
          this.loading.set(false)
          this.initialize(config)
          this.store.next(config)
          this.settingsService.initializeSettings().subscribe()
          this.toastService.showSuccess($localize`File successfully updated`)
        },
        error: (e) => {
          this.loading.set(false)
          this.toastService.showError(
            $localize`An error occurred uploading file`,
            e
          )
        },
      })
  }

  public isSet(key: string): boolean {
    return this.configForm.get(key).value != null
  }

  public isExternallyConfigured(configKey: string): boolean {
    return this.externallyConfiguredVariables.has(configKey)
  }

  public resetOption(key: string) {
    this.configForm.get(key).setValue(null)
  }

  private llmModelOverrides(kind: 'llm' | 'embedding'): Record<string, string> {
    const formValue = this.configForm.value
    if (kind === 'embedding') {
      return {
        llm_embedding_backend: formValue['llm_embedding_backend'],
        llm_embedding_model: formValue['llm_embedding_model'] ?? '',
        llm_embedding_api_key: formValue['llm_embedding_api_key'] ?? '',
        llm_embedding_endpoint: formValue['llm_embedding_endpoint'] ?? '',
      }
    }
    return {
      llm_backend: formValue['llm_backend'],
      llm_model: formValue['llm_model'] ?? '',
      llm_api_key: formValue['llm_api_key'] ?? '',
      llm_endpoint: formValue['llm_endpoint'] ?? '',
    }
  }

  public testLLMConnection(deep = false) {
    const formValue = this.configForm.value
    // The JSON option is edited as a string; send it as an object like
    // the backend receives it after save.
    let extraParams: object | null | undefined
    const extraParamsRaw = formValue['llm_extra_params']
    if (
      extraParamsRaw !== null &&
      extraParamsRaw !== undefined &&
      extraParamsRaw.toString().length > 0
    ) {
      try {
        extraParams = JSON.parse(extraParamsRaw.toString())
      } catch {
        this.toastService.showError(
          $localize`Invalid JSON in Extra Parameters, fix it before testing.`
        )
        return
      }
    }
    this.testingLLMConnection.set(true)
    this.configService
      .testLLMConnection({
        llm_backend: formValue['llm_backend'],
        llm_model: formValue['llm_model'] ?? undefined,
        llm_api_key: formValue['llm_api_key'] ?? undefined,
        llm_endpoint: formValue['llm_endpoint'] ?? undefined,
        llm_request_timeout: formValue['llm_request_timeout'] ?? undefined,
        llm_temperature: formValue['llm_temperature'] ?? undefined,
        llm_extra_params: extraParams,
        deep,
      })
      .pipe(takeUntil(this.unsubscribeNotifier), first())
      .subscribe({
        next: (result) => {
          this.testingLLMConnection.set(false)
          if (result.success) {
            this.toastService.showSuccess(
              $localize`LLM connection successful: ${result.message}`
            )
            this.fetchModels('llm')
          } else {
            this.toastService.showError(
              $localize`LLM connection failed: ${result.message}`
            )
            this.llmModels.set([])
            this.llmModelsLoaded.set(false)
            this.llmModelsError.set(result.message)
          }
        },
        error: (e) => {
          this.testingLLMConnection.set(false)
          this.toastService.showError(
            $localize`Error testing LLM connection`,
            e
          )
        },
      })
  }

  public testEmbeddingConnection(deep = false) {
    const formValue = this.configForm.value
    this.testingEmbeddingConnection.set(true)
    this.configService
      .testEmbeddingConnection({
        llm_embedding_backend: formValue['llm_embedding_backend'],
        llm_embedding_model: formValue['llm_embedding_model'] ?? undefined,
        llm_embedding_api_key: formValue['llm_embedding_api_key'] ?? undefined,
        llm_embedding_endpoint:
          formValue['llm_embedding_endpoint'] ?? undefined,
        llm_request_timeout: formValue['llm_request_timeout'] ?? undefined,
        deep,
      })
      .pipe(takeUntil(this.unsubscribeNotifier), first())
      .subscribe({
        next: (result) => {
          this.testingEmbeddingConnection.set(false)
          if (result.success) {
            this.toastService.showSuccess(
              $localize`Embedding connection successful: ${result.message}`
            )
            this.fetchModels('embedding')
          } else {
            this.toastService.showError(
              $localize`Embedding connection failed: ${result.message}`
            )
            this.llmEmbeddingModels.set([])
            this.llmEmbeddingModelsLoaded.set(false)
          }
        },
        error: (e) => {
          this.testingEmbeddingConnection.set(false)
          this.toastService.showError(
            $localize`Error testing embedding connection`,
            e
          )
        },
      })
  }

  public fetchModels(kind: 'llm' | 'embedding') {
    const loading =
      kind === 'llm' ? this.loadingLLMModels : this.loadingLLMEmbeddingModels
    const models: WritableSignal<string[]> =
      kind === 'llm' ? this.llmModels : this.llmEmbeddingModels
    const error: WritableSignal<string | null> =
      kind === 'llm' ? this.llmModelsError : this.llmEmbeddingModelsError
    const loaded =
      kind === 'llm' ? this.llmModelsLoaded : this.llmEmbeddingModelsLoaded
    loading.set(true)
    this.configService
      .listLLMModels(kind, this.llmModelOverrides(kind))
      .pipe(takeUntil(this.unsubscribeNotifier), first())
      .subscribe({
        next: (result) => {
          loading.set(false)
          models.set(result.models ?? [])
          loaded.set(true)
          error.set(result.message ?? null)
          const control = this.configForm.get(
            kind === 'llm' ? 'llm_model' : 'llm_embedding_model'
          )
          const available = models()
          if (available.length === 1 && control && !control.value) {
            // Untyped FormGroup.get() infers AbstractControl<never>; the
            // auto-fill value is a plain string either way.
            ;(control as unknown as FormControl).setValue(available[0])
          }
        },
        error: (e) => {
          loading.set(false)
          models.set([])
          loaded.set(false)
          error.set($localize`Could not load the model list`)
        },
      })
  }

  public getLLMModelOptions(key: string): string[] {
    switch (key) {
      case 'llm_model':
        return this.llmModels()
      case 'llm_embedding_model':
        return this.llmEmbeddingModels()
      default:
        return []
    }
  }

  public getLLMModelsLoading(key: string): boolean {
    return key === 'llm_model'
      ? this.loadingLLMModels()
      : this.loadingLLMEmbeddingModels()
  }

  public getLLMModelsError(key: string): string | null {
    if (key === 'llm_model') return this.llmModelsError()
    if (key === 'llm_embedding_model') return this.llmEmbeddingModelsError()
    return null
  }

  public getLLMModelsLoaded(key: string): boolean {
    return key === 'llm_model'
      ? this.llmModelsLoaded()
      : this.llmEmbeddingModelsLoaded()
  }
}
