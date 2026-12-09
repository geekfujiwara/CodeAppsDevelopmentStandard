// Azure Functions reserves the root /admin namespace for its host API.
export const PAGES = {
  home: '/',
  present: '/present',
  setup: '/manage',
  control: '/manage/control',
  questions: '/manage/questions',
  results: '/manage/results',
  access: '/manage/access',
} as const;
