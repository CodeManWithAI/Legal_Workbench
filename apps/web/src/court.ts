export const courtStages = [
  '庭前准备', '模拟开庭', '举证质证', '法庭辩论', '最后陈述', '中立审查', '庭审复盘报告',
] as const
export type CourtStage = typeof courtStages[number]

export function courtStage(value: string | null): CourtStage {
  return courtStages.find(stage => stage === value) ?? courtStages[0]
}
