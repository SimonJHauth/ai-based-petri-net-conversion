import { readFile, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import type { Arc, OperatorTransition, PetriNet, Place, SubProcess, Transition } from '../src/types/petri-net.ts'
import type { SimulationConfig, TimeModel } from '../src/types/simulation.ts'
import type { Trigger } from '../src/types/triggers.ts'

type JsonRecord = Record<string, unknown>

export interface WoPeDJson extends PetriNet {
  metadata?: JsonRecord
  subNets?: Record<string, PetriNet>
  simulation?: {
    config?: SimulationConfig
    timeModel?: TimeModel
    [key: string]: unknown
  }
  timeModel?: TimeModel
  config?: SimulationConfig
  [key: string]: unknown
}

export type LeanOperatorType =
  | 'AND_SPLIT'
  | 'AND_JOIN'
  | 'XOR_SPLIT'
  | 'XOR_JOIN'
  | 'AND_SPLIT_JOIN'
  | 'XOR_SPLIT_JOIN'
  | 'AND_JOIN_XOR_SPLIT'
  | 'XOR_JOIN_AND_SPLIT'

export interface LeanPlace {
  id: string
  name?: string
  tokens?: number
  capacity?: number
}

export interface LeanTransition {
  id: string
  name?: string
  label?: string
  type?: LeanOperatorType
  triggers?: Array<Record<string, string | number>>
}

export interface LeanArc {
  from: string
  to: string
  weight?: number
}

export interface LeanSubProcess {
  id: string
  name?: string
  subNetId: string
  net?: LeanWopedNet
}

export interface LeanWopedNet {
  format: 'lean-woped'
  id: string
  name?: string
  places: LeanPlace[]
  transitions: LeanTransition[]
  subProcesses: LeanSubProcess[]
  arcs: LeanArc[]
}

const OPERATOR_TYPES: Record<OperatorTransition['operatorType'], LeanOperatorType> = {
  'and-split': 'AND_SPLIT',
  'and-join': 'AND_JOIN',
  'xor-split': 'XOR_SPLIT',
  'xor-join': 'XOR_JOIN',
  'and-split-join': 'AND_SPLIT_JOIN',
  'xor-split-join': 'XOR_SPLIT_JOIN',
  'and-join-xor-split': 'AND_JOIN_XOR_SPLIT',
  'xor-join-and-split': 'XOR_JOIN_AND_SPLIT',
}

const isRecord = (value: unknown): value is JsonRecord =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const optionalName = (name: string | undefined, id: string): string | undefined =>
  name?.trim() && name !== id ? name : undefined

const normalizeOperatorType = (type: OperatorTransition['operatorType']): LeanOperatorType => {
  const normalized = OPERATOR_TYPES[type]
  if (!normalized) throw new Error(`Unsupported operator type: ${String(type)}`)
  return normalized
}

function leanTrigger(trigger: Trigger): Record<string, string | number> | undefined {
  switch (trigger.type) {
    case 'time':
      return {
        type: 'TIME',
        delay: trigger.delay,
        timeUnit: trigger.timeUnit,
      }
    case 'message':
      return {
        type: 'MESSAGE',
        messageType: trigger.messageType,
        ...(trigger.source ? { source: trigger.source } : {}),
      }
    default:
      return undefined
  }
}

function toLeanPlace(place: Place): LeanPlace {
  return {
    id: place.id,
    ...(optionalName(place.name, place.id) ? { name: optionalName(place.name, place.id) } : {}),
    ...(place.tokens > 0 ? { tokens: place.tokens } : {}),
    ...(place.capacity > 0 ? { capacity: place.capacity } : {}),
  }
}

function toLeanTransition(
  transition: Transition,
  operatorType?: OperatorTransition['operatorType'],
): LeanTransition {
  const triggers = transition.triggers
    ?.map(leanTrigger)
    .filter((trigger): trigger is Record<string, string | number> => trigger !== undefined)
  return {
    id: transition.id,
    ...(optionalName(transition.name, transition.id) ? { name: optionalName(transition.name, transition.id) } : {}),
    ...(transition.label?.trim() ? { label: transition.label } : {}),
    ...(operatorType ? { type: normalizeOperatorType(operatorType) } : {}),
    ...(triggers?.length
      ? { triggers }
      : {}),
  }
}

function toLeanArc(arc: Arc): LeanArc {
  return {
    from: arc.sourceId,
    to: arc.targetId,
    ...(arc.weight > 1 ? { weight: arc.weight } : {}),
  }
}

function convertNet(
  input: WoPeDJson,
  subNets: Record<string, PetriNet>,
  resolving: Set<string>,
): LeanWopedNet {
  const operators = input.operators ?? []
  const subprocesses = input.subProcesses ?? []
  const transitions = [
    ...input.transitions.map((transition) => toLeanTransition(transition)),
    ...operators.map((operator) => toLeanTransition(operator, operator.operatorType)),
  ]

  const leanSubProcesses: LeanSubProcess[] = subprocesses.map((subProcess: SubProcess) => {
    const result: LeanSubProcess = {
      id: subProcess.id,
      ...(optionalName(subProcess.name, subProcess.id) ? { name: optionalName(subProcess.name, subProcess.id) } : {}),
      subNetId: subProcess.subNetId,
    }
    const subNet = subNets[subProcess.subNetId]
    if (subNet && !resolving.has(subProcess.subNetId)) {
      const nextResolving = new Set(resolving)
      nextResolving.add(subProcess.subNetId)
      result.net = convertNet(subNet as WoPeDJson, subNets, nextResolving)
    }
    return result
  })

  const net: LeanWopedNet = {
    format: 'lean-woped',
    id: input.id,
    ...(input.name?.trim() ? { name: input.name } : {}),
    places: input.places.map(toLeanPlace),
    transitions,
    subProcesses: leanSubProcesses,
    arcs: input.arcs.map(toLeanArc),
  }

  return net
}

/**
 * Convert a WoPeD-Next JSON model to the compact Lean WoPeD representation.
 * The native process model is retained; UI and simulation configuration are
 * intentionally projected out.
 */
export function convertToLeanWoped(input: WoPeDJson): LeanWopedNet {
  if (!input || typeof input !== 'object') throw new Error('Expected a WoPeD-Next JSON object')
  if (!Array.isArray(input.places) || !Array.isArray(input.transitions) || !Array.isArray(input.arcs)) {
    throw new Error('Input must include places, transitions, and arcs arrays')
  }
  const subNets = input.subNets ?? {}
  return convertNet(input, subNets, new Set())
}

function estimateTokens(characters: number): number {
  return Math.ceil(characters / 4)
}

function percentageReduction(before: number, after: number): string {
  return before === 0 ? '0.0%' : `${(((before - after) / before) * 100).toFixed(1)}%`
}

async function runCli(args: string[]): Promise<void> {
  const [inputPath, outputPath] = args
  if (!inputPath || !outputPath) {
    throw new Error('Usage: node scripts/toLeanWoped.ts <input.json> <output.json>')
  }

  const source = await readFile(inputPath, 'utf8')
  let parsed: unknown
  try {
    parsed = JSON.parse(source)
  } catch (error) {
    throw new Error(`Invalid JSON in "${inputPath}": ${error instanceof Error ? error.message : String(error)}`)
  }
  if (!isRecord(parsed)) throw new Error('Input JSON root must be an object')

  const lean = convertToLeanWoped(parsed as unknown as WoPeDJson)
  const output = `${JSON.stringify(lean, null, 2)}\n`
  await writeFile(outputPath, output, 'utf8')

  const beforeTokens = estimateTokens(source.length)
  const afterTokens = estimateTokens(output.length)
  console.log(`Characters: ${source.length} -> ${output.length} (${percentageReduction(source.length, output.length)} reduction)`)
  console.log(`Estimated tokens (~4 chars/token): ${beforeTokens} -> ${afterTokens} (${percentageReduction(beforeTokens, afterTokens)} reduction)`)
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  runCli(process.argv.slice(2)).catch((error: unknown) => {
    console.error(error instanceof Error ? error.message : String(error))
    process.exitCode = 1
  })
}
