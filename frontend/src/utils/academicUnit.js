export function departmentLabel(recordOrDepartment, fallbackSchool = '') {
  const department = typeof recordOrDepartment === 'object'
    ? recordOrDepartment?.department
    : recordOrDepartment
  const school = typeof recordOrDepartment === 'object'
    ? recordOrDepartment?.school
    : fallbackSchool

  const cleanDepartment = String(department || '')
    .trim()
    .replace(/\s*\(No department mapped\)/gi, ' (School-level)')
  const cleanSchool = String(school || '').trim()

  if (cleanDepartment) return cleanDepartment
  if (cleanSchool) return `${cleanSchool} (School-level)`
  return 'Unassigned'
}
