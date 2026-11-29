import SkillLibraryCard from '@/components/skill-library'

/**
 * 技能库管理页 (左侧菜单固定标签).
 *
 * 页面本体是 `components/skill-library` 的卡片: 内容是一张表格, 撑满标签页宽度
 * (与设置页那种窄表单不同, 不限宽)。技能库是托管式 skill / command 的唯一真源,
 * "挂载到哪个实例"由实例详情页决定。
 */
export default function Skills() {
  return <SkillLibraryCard />
}