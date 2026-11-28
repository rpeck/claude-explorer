/// <reference types="node" />
/**
 * R130 security, S1 (_orchestration/R130-SECURITY.md): the start command is
 * safe in every shell. Explorer cannot know which shell the user pastes into
 * (bash, zsh, cmd.exe, PowerShell), so one rule applies everywhere:
 *
 *   - Safe characters: Unicode letters and digits, space, and - _ . , : / # @ + =.
 *     {cwd} also keeps \ and ~.
 *   - {title}: each character outside the safe set becomes a space, runs of
 *     spaces become one space, the ends are trimmed, and the value fills as
 *     ' + value + '. A value that starts with "-" keeps its leading space
 *     inside the quotes. An empty result fills as ''.
 *   - {cwd}: an absolute path whose characters are all safe fills as
 *     ' + path + ', unchanged. Any other value fills as ''.
 *
 * A test marked `it.fails` fails on the code before the fix (R130 security);
 * the orchestrator turns it into a plain `it` at the combine.
 *
 * The shell tests run bash and zsh interactively (history expansion on), with
 * an empty HOME and no rc files, in a new temp folder. Fake `calc`, `id`, `x`
 * and `y` programs come first on PATH and leave a marker file when they run,
 * so "no command ran" is checked, not assumed. A shell that is not installed
 * is skipped. cmd.exe and PowerShell are not on the test machines; the
 * character rule above is what makes the value inert there.
 */
import { spawnSync } from 'node:child_process'
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readdirSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { importModule } from '@/test/codex/codexHelpers'

type Values = { repo: string | null; issue: number; title: string; cwd: string }
type Fill = (template: string, values: Values) => string

async function fill(): Promise<Fill> {
  return (await importModule<{ fillStartCommand: Fill }>('@/components/tickets/startCommand')).fillStartCommand
}

const BASE: Values = { repo: 'fixture-org/alpha', issue: 84, title: 'Fix search', cwd: '/home/fixture/alpha' }

/** One filled {title}: a pair of ' around safe characters and spaces only. */
const SAFE_TITLE_WORD = /^'[\p{L}\p{N} _.,:/#@+=-]*'$/u

/**
 * Each {title} value of the contract, with the text that S1 keeps.
 * `today` is true when the code before the fix already fills it that way.
 */
const TITLES: { value: string; kept: string; today: boolean }[] = [
  { value: 'x & calc', kept: 'x calc', today: false },
  { value: "x'; calc; '", kept: 'x calc', today: false },
  { value: '$(id)', kept: 'id', today: false },
  { value: '`id`', kept: 'id', today: false },
  { value: '%PATH%', kept: 'PATH', today: false },
  { value: '!x!', kept: 'x', today: false },
  { value: '^', kept: '', today: false },
  { value: '|', kept: '', today: false },
  { value: '<', kept: '', today: false },
  { value: '>', kept: '', today: false },
  { value: '(x)', kept: 'x', today: false },
  { value: '"', kept: '', today: false },
  { value: 'a\nb', kept: 'a b', today: true },
  { value: '-x', kept: ' -x', today: true },
  { value: '{issue}', kept: 'issue', today: false },
  { value: 'ünïcødé 名前', kept: 'ünïcødé 名前', today: true },
]

/** `it`, or `it.fails` (R130 security) for a case the code before the fix gets wrong. */
function itR130(today: boolean): typeof it | typeof it.fails {
  return today ? it : it.fails
}

describe('S1: fillStartCommand keeps only safe characters in {title}', () => {
  for (const { value, kept, today } of TITLES) {
    itR130(today)(`fills the title ${JSON.stringify(value)} as '${kept}'`, async () => {
      const f = await fill()
      const word = f('{title}', { ...BASE, title: value })
      expect(word).toMatch(SAFE_TITLE_WORD)
      expect(word).toBe(`'${kept}'`)
    })
  }

  it('keeps a title of safe characters unchanged', async () => {
    const f = await fill()
    const title = 'Fix #84: a-b_c.d, e/f @g +h =i'
    expect(f('{title}', { ...BASE, title })).toBe(`'${title}'`)
  })

  it('an empty title fills as an empty word', async () => {
    const f = await fill()
    expect(f('a {title} b', { ...BASE, title: '' })).toBe("a '' b")
  })

  // R130 security: today the ' and ; of the title stay in the command.
  it.fails('fills a full template with a hostile title', async () => {
    const f = await fill()
    const line = f('cd {cwd} && claude "Fix {repo}#{issue}: "{title}', { ...BASE, title: "x'; calc; '" })
    expect(line).toBe('cd \'/home/fixture/alpha\' && claude "Fix fixture-org/alpha#84: "\'x calc\'')
  })
})

describe('S1: fillStartCommand fills {cwd} only when every character is safe', () => {
  for (const cwd of ['C:\\Users\\a b\\proj', 'D:/work/proj', '/home/fixture/~old', '/home/名前/proj-1.2']) {
    it(`keeps the safe path ${JSON.stringify(cwd)} unchanged`, async () => {
      const f = await fill()
      expect(f('{cwd}', { ...BASE, cwd })).toBe(`'${cwd}'`)
    })
  }

  for (const cwd of ['C:\\a&b', '/tmp/x;y', "/tmp/it's"]) {
    // R130 security: today the path is quoted for POSIX shells and kept.
    it.fails(`fills the path ${JSON.stringify(cwd)} as ''`, async () => {
      const f = await fill()
      expect(f('{cwd}', { ...BASE, cwd })).toBe("''")
    })
  }

  for (const ch of ['$', '`', '%', '!', '^', '|', '<', '>', '(', ')', '"', "'", '&', ';', '\n', '*', '?']) {
    // R130 security: today the path is quoted for POSIX shells and kept.
    it.fails(`fills a path with ${JSON.stringify(ch)} as ''`, async () => {
      const f = await fill()
      expect(f('{cwd}', { ...BASE, cwd: `/home/fixture/a${ch}b` })).toBe("''")
    })
  }

  it('a cwd that is not absolute still fills as an empty word', async () => {
    const f = await fill()
    expect(f('{cwd}', { ...BASE, cwd: 'relative/path' })).toBe("''")
    expect(f('{cwd}', { ...BASE, cwd: '-rf' })).toBe("''")
  })
})

const SHELLS = {
  bash: { args: ['--norc', '--noprofile', '-i', '-o', 'histexpand'] },
  zsh: { args: ['-f', '-i', '-o', 'BANG_HIST'] },
} as const

function installed(shell: string): boolean {
  return spawnSync('/bin/sh', ['-c', `command -v ${shell}`]).status === 0
}

const FAKE_PROGRAMS = ['calc', 'id', 'x', 'y']

/**
 * Run one command line in an interactive shell. Returns the lines between the
 * markers, and the files that appeared in the work folder (a fake program
 * that ran leaves `ran-<name>` there).
 */
function run(shell: keyof typeof SHELLS, line: string): { out: string[]; files: string[] } {
  const dir = mkdtempSync(join(tmpdir(), 'r130-shell-'))
  const work = join(dir, 'work')
  const bin = join(dir, 'bin')
  mkdirSync(work)
  mkdirSync(bin)
  for (const name of FAKE_PROGRAMS) {
    const path = join(bin, name)
    writeFileSync(path, `#!/bin/sh\n: > '${join(work, `ran-${name}`)}'\n`)
    chmodSync(path, 0o755)
  }
  const input = `printf '%s\\n' __BEGIN__; ${line}; printf '%s\\n' __END__\nexit\n`
  const r = spawnSync(shell, [...SHELLS[shell].args], {
    cwd: work,
    input,
    encoding: 'utf8',
    env: { HOME: work, PATH: `${bin}:/usr/bin:/bin`, HISTFILE: '', PS1: '', LANG: 'C.UTF-8' },
    timeout: 10_000,
  })
  const lines = (r.stdout ?? '').split('\n')
  const begin = lines.findIndex((l: string) => l.endsWith('__BEGIN__'))
  const end = lines.findIndex((l: string, i: number) => i > begin && l.endsWith('__END__'))
  const out = begin >= 0 && end > begin ? lines.slice(begin + 1, end) : ['<no markers>', r.stdout ?? '', r.stderr ?? '']
  return { out, files: existsSync(work) ? readdirSync(work) : [] }
}

for (const shell of Object.keys(SHELLS) as (keyof typeof SHELLS)[]) {
  describe.skipIf(!installed(shell))(`S1: the filled command in ${shell}`, () => {
    for (const { value, kept, today } of TITLES) {
      itR130(today)(`prints the title ${JSON.stringify(value)} as one line '${kept}', and runs nothing`, async () => {
        const f = await fill()
        const { out, files } = run(shell, f("printf '%s\\n' {title}", { ...BASE, title: value }))
        expect(out).toEqual([kept])
        expect(files).toEqual([])
      })
    }

    for (const cwd of ['C:\\a&b', '/tmp/x;y', "/tmp/it's", '/tmp/$(id)']) {
      // R130 security: today the path is printed as it is, not as ''.
      it.fails(`prints the cwd ${JSON.stringify(cwd)} as one empty line, and runs nothing`, async () => {
        const f = await fill()
        const { out, files } = run(shell, f("printf '%s\\n' {cwd}", { ...BASE, cwd }))
        expect(out).toEqual([''])
        expect(files).toEqual([])
      })
    }

    it('prints a safe cwd unchanged', async () => {
      const f = await fill()
      const cwd = 'C:\\Users\\a b\\proj'
      const { out, files } = run(shell, f("printf '%s\\n' {cwd}", { ...BASE, cwd }))
      expect(out).toEqual([cwd])
      expect(files).toEqual([])
    })
  })
}
