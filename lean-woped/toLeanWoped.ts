import { readFile, writeFile } from 'node:fs/promises'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import type { Arc, OperatorTransition, PetriNet, Place, SubProcess, Transition } from '../src/types/petri-net.ts'
import type { ResourceAllocation, ResourceDefinition, ResourceGroup, ResourceRole } from '../src/stores/resources.ts'
import type { ResourceModel, ResourceRequirement, SimulationConfig, TimeModel } from '../src/types/simulation.ts'
import type { Trigger } from '../src/types/triggers.ts'

type JsonRecord = Record<string, unknown>

export interface WoPeDJson extends PetriNet {
  metadata?: JsonRecord
  subNets?: Record<string, PetriNet>
  resources?: ResourceDefinition[]
  roles?: ResourceRole[]
  groups?: ResourceGroup[]
  orgUnits?: ResourceGroup[]
  allocations?: ResourceAllocation[]
  resourceModel?: ResourceModel
  simulation?: {
    config?: SimulationConfig
    timeModel?: TimeModel
    resourceModel?: ResourceModel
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
  resources?: Array<{ resource: string; units: number }>
}

export interface LeanArc {
  from: string
  to: string
  weight?: number
}

export interface LeanResource {
  id: string
  name?: string
  type?: ResourceDefinition['type']
  capacity?: number
  role?: string
  orgUnit?: string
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
  resources?: LeanResource[]
  roles?: Array<{ id: string; name?: string }>
  orgUnits?: Array<{ id: string; name?: string }>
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

function leanTrigger(trigger: Trigger): Record<string, string | number> {
  switch (trigger.type) {
    case 'time':
      return {
        type: 'TIME',
        delay: trigger.delay,
        timeUnit: trigger.timeUnit,
      }
    case 'resource':
      return {
        type: 'RESOURCE',
        resource: trigger.resourceId,
        quantity: trigger.quantity,
        ...(trigger.role ? { role: trigger.role } : {}),
      }
    case 'message':
      return {
        type: 'MESSAGE',
        messageType: trigger.messageType,
        ...(trigger.source ? { source: trigger.source } : {}),
      }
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
  requirements: ResourceRequirement[] = [],
): LeanTransition {
  return {
    id: transition.id,
    ...(optionalName(transition.name, transition.id) ? { name: optionalName(transition.name, transition.id) } : {}),
    ...(transition.label?.trim() ? { label: transition.label } : {}),
    ...(operatorType ? { type: normalizeOperatorType(operatorType) } : {}),
    ...(transition.triggers?.length
      ? { triggers: transition.triggers.map(leanTrigger) }
      : {}),
    ...(requirements.length
      ? {
          resources: requirements.map((requirement) => ({
            resource: requirement.resourceId,
            units: requirement.units,
          })),
        }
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

function resourceRequirements(input: WoPeDJson, resourceModel: ResourceModel | undefined): Map<string, ResourceRequirement[]> {
  const requirements = new Map<string, ResourceRequirement[]>()
  const add = (transitionId: string, requirement: ResourceRequirement) => {
    const current = requirements.get(transitionId) ?? []
    if (!current.some((item) =>
      item.resourceId === requirement.resourceId && item.units === requirement.units
    )) {
      current.push(requirement)
    }
    requirements.set(transitionId, current)
  }

  for (const [transitionId, items] of Object.entries(resourceModel?.transitionResources ?? {})) {
    for (const requirement of items) add(transitionId, requirement)
  }
  for (const allocation of input.allocations ?? []) {
    add(allocation.transitionId, { resourceId: allocation.resourceId, units: allocation.units })
  }
  return requirements
}

function toLeanResources(input: WoPeDJson, resourceModel: ResourceModel | undefined): LeanResource[] {
  const roles = new Map((input.roles ?? []).map((role) => [role.id, role.name]))
  const groups = input.orgUnits ?? input.groups ?? []
  const orgUnits = new Map(groups.map((group) => [group.id, group.name]))
  const resourcesById = new Map<string, ResourceDefinition | ResourceModel['resources'][number]>()

  for (const resource of input.resources ?? []) resourcesById.set(resource.id, resource)
  for (const resource of resourceModel?.resources ?? []) {
    const existing = resourcesById.get(resource.id)
    resourcesById.set(resource.id, existing ? { ...resource, ...existing } : resource)
  }

  return Array.from(resourcesById.values(), (resource) => {
    const extended = resource as ResourceDefinition
    const role = extended.roleId ? roles.get(extended.roleId) ?? extended.roleId : undefined
    const orgUnitId = extended.groupId ?? ('orgUnitId' in extended ? String(extended.orgUnitId) : undefined)
    const orgUnit = orgUnitId ? orgUnits.get(orgUnitId) ?? orgUnitId : undefined
    return {
      id: resource.id,
      ...(optionalName(resource.name, resource.id) ? { name: optionalName(resource.name, resource.id) } : {}),
      ...('type' in resource ? { type: resource.type } : {}),
      ...(resource.capacity > 0 ? { capacity: resource.capacity } : {}),
      ...(role ? { role } : {}),
      ...(orgUnit ? { orgUnit } : {}),
    }
  })
}

function convertNet(
  input: WoPeDJson,
  subNets: Record<string, PetriNet>,
  parentRequirements: Map<string, ResourceRequirement[]>,
  resolving: Set<string>,
): LeanWopedNet {
  const operators = input.operators ?? []
  const subprocesses = input.subProcesses ?? []
  const transitions = [
    ...input.transitions.map((transition) =>
      toLeanTransition(transition, undefined, parentRequirements.get(transition.id)),
    ),
    ...operators.map((operator) =>
      toLeanTransition(operator, operator.operatorType, parentRequirements.get(operator.id)),
    ),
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
      result.net = convertNet(
        subNet as WoPeDJson,
        subNets,
        resourceRequirements(subNet as WoPeDJson, undefined),
        nextResolving,
      )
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

  const resources = toLeanResources(input, isRecord(input.simulation) ? input.simulation.resourceModel as ResourceModel | undefined : input.resourceModel)
  if (resources.length) net.resources = resources
  if (input.roles?.length) {
    net.roles = input.roles.map((role) => ({
      id: role.id,
      ...(optionalName(role.name, role.id) ? { name: optionalName(role.name, role.id) } : {}),
    }))
  }
  const orgUnits = input.orgUnits ?? input.groups
  if (orgUnits?.length) {
    net.orgUnits = orgUnits.map((group) => ({
      id: group.id,
      ...(optionalName(group.name, group.id) ? { name: optionalName(group.name, group.id) } : {}),
    }))
  }
  return net
}

/**
 * Convert a WoPeD-Next JSON model to the compact Lean WoPeD representation.
 * The native model and optional resource extensions are read; UI and simulation
 * configuration are intentionally projected out.
 */
export function convertToLeanWoped(input: WoPeDJson): LeanWopedNet {
  if (!input || typeof input !== 'object') throw new Error('Expected a WoPeD-Next JSON object')
  if (!Array.isArray(input.places) || !Array.isArray(input.transitions) || !Array.isArray(input.arcs)) {
    throw new Error('Input must include places, transitions, and arcs arrays')
  }
  const subNets = input.subNets ?? {}
  const simulation = isRecord(input.simulation) ? input.simulation : undefined
  const resourceModel = (simulation?.resourceModel as ResourceModel | undefined) ?? input.resourceModel
  return convertNet(input, subNets, resourceRequirements(input, resourceModel), new Set())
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
