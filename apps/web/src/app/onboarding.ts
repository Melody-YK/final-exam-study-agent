export type OnboardingTarget = 'library' | 'qa' | 'notes' | 'graph' | 'learning'

export interface OnboardingStep {
  id: string
  title: string
  summary: string
  targetLabel: string
  target: OnboardingTarget
  route: string
  effects: string[]
  outcome: string
  actionLabel: string
}

export interface OnboardingRecord {
  version: 1
  completed: boolean
  step: number
  updatedAt: string
}

export const ONBOARDING_VERSION = 1
export const ONBOARDING_STORAGE_PREFIX = 'study-agent.onboarding.v1'

export const onboardingSteps: readonly OnboardingStep[] = [
  {
    id: 'overview',
    title: '这个工作区不是聊天框',
    summary:
      '它把课件变成可引用的资料，再把资料变成问答、笔记、概念图和练习。顺序走对，后面每一步才有可靠的依据。',
    targetLabel: '从「资料」开始',
    target: 'library',
    route: '/',
    effects: [
      '课件先解析成页或章节片段，再建立检索索引。',
      '问答、笔记和图谱都会尽量回到原页。',
      '资料不足时，系统会拒绝回答，而不是编一个答案。',
    ],
    outcome: '完成这轮引导后，你知道每个页面该在什么时候用。',
    actionLabel: '从资料开始',
  },
  {
    id: 'library',
    title: '资料：先让课件进来',
    summary:
      '这里是整条流程的入口。上传 PDF 或 Markdown，等待解析和索引完成，再开始提问或生成笔记。',
    targetLabel: '导航栏「资料」',
    target: 'library',
    route: '/',
    effects: [
      '上传后先解析页面或章节，生成可定位的片段。',
      '审核通过且索引就绪后，片段才能被问答和笔记使用。',
      '解析成功不等于可问答；状态显示索引就绪才算完成。',
    ],
    outcome: '你会看到资料状态、页数/章节和是否已经可用于检索。',
    actionLabel: '去上传资料',
  },
  {
    id: 'qa',
    title: '问答：用问题检验资料',
    summary:
      '问一个课程问题，系统先检索证据，再生成带引用的回答。证据不够时会明确拒答。',
    targetLabel: '导航栏「问答」',
    target: 'qa',
    route: '/qa',
    effects: [
      '回答里会附上页码或章节来源，可以点开原文。',
      '资料没有覆盖的问题会显示证据不足，不会假装知道。',
      '追问会保留当前会话上下文，避免重复解释。',
    ],
    outcome: '你会先看到回答结论，再看到支撑它的原页和片段。',
    actionLabel: '去问第一个问题',
  },
  {
    id: 'notes',
    title: '笔记：先选风格，再生成',
    summary:
      '笔记不是通用摘要。你可以选择考前速记、结构提纲、完整讲义、概念入门或题型精练。',
    targetLabel: '导航栏「笔记」',
    target: 'notes',
    route: '/notes',
    effects: [
      '「概念入门」适合术语看不懂，「题型精练」适合已经想练题。',
      '生成是异步批次，离开页面后可以回来继续查看。',
      '正式生成的笔记会绑定资料来源；来源失效时会提示。',
    ],
    outcome: '你会得到一份按所选风格组织、能回到课件的笔记。',
    actionLabel: '去生成笔记',
  },
  {
    id: 'graph',
    title: '概念地图：看关系，不替代证据',
    summary:
      '概念地图把资料里的概念和共同出现关系铺开。点节点看直接关系，再进词典条目看摘录和证据。',
    targetLabel: '导航栏「概念地图」',
    target: 'graph',
    route: '/graph',
    effects: [
      '默认展示完整全景图，也可以切回核心概念。',
      '单击节点只更新详情，不会立刻打开原文。',
      '词典条目中的定义和约束需要单独补全，未补全时只展示真实摘录。',
    ],
    outcome: '你会看到概念之间的关系，并能从关系回到具体课件页。',
    actionLabel: '去打开概念地图',
  },
  {
    id: 'learning',
    title: '练习：把不会的变成题',
    summary:
      '选择章节或概念范围，生成练习批次，再用掌握度和错题决定下一轮复习。',
    targetLabel: '导航栏「练习」',
    target: 'learning',
    route: '/learning',
    effects: [
      '题目会尽量绑定课程来源和当前索引。',
      '答题草稿会保留，刷新后可以恢复。',
      '结果页会显示掌握度、需要复习的单元和来源证据。',
    ],
    outcome: '你会从“看懂了”走到“能独立答对”，而不是停在阅读。',
    actionLabel: '去开始练习',
  },
] as const

export function onboardingStorageKey(accountId: string): string {
  return `${ONBOARDING_STORAGE_PREFIX}:${accountId}`
}

export function loadOnboarding(accountId: string): OnboardingRecord | null {
  try {
    const raw = window.localStorage.getItem(onboardingStorageKey(accountId))
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<OnboardingRecord>
    if (
      parsed.version !== ONBOARDING_VERSION ||
      typeof parsed.completed !== 'boolean' ||
      typeof parsed.step !== 'number' ||
      !Number.isInteger(parsed.step) ||
      parsed.step < 0 ||
      parsed.step >= onboardingSteps.length
    ) {
      return null
    }
    return {
      version: ONBOARDING_VERSION,
      completed: parsed.completed,
      step: parsed.step,
      updatedAt: typeof parsed.updatedAt === 'string' ? parsed.updatedAt : '',
    }
  } catch {
    return null
  }
}

export function saveOnboarding(accountId: string, step: number, completed: boolean): void {
  const boundedStep = Math.max(0, Math.min(onboardingSteps.length - 1, Math.trunc(step)))
  try {
    window.localStorage.setItem(
      onboardingStorageKey(accountId),
      JSON.stringify({
        version: ONBOARDING_VERSION,
        completed,
        step: boundedStep,
        updatedAt: new Date().toISOString(),
      } satisfies OnboardingRecord),
    )
  } catch {
    // A blocked storage area must not break the workspace.
  }
}

export function onboardingIsComplete(accountId: string): boolean {
  return loadOnboarding(accountId)?.completed === true
}
