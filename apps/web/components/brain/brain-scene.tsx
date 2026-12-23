'use client'

import { useRef, useMemo } from 'react'
import { Canvas, useFrame } from '@react-three/fiber'
import { OrbitControls, Float, Sphere, Line } from '@react-three/drei'
import { EffectComposer, Bloom, Vignette } from '@react-three/postprocessing'
import * as THREE from 'three'
import type { BrainState } from '@/types'

interface BrainSceneProps {
  brainState: BrainState
}

// Color mapping based on brain state
function getStateColor(state: BrainState): THREE.Color {
  switch (state) {
    case 'thinking': return new THREE.Color('#22d3ee')
    case 'planning': return new THREE.Color('#a78bfa')
    case 'retrieving': return new THREE.Color('#8b5cf6')
    case 'executing': return new THREE.Color('#34d399')
    case 'communicating': return new THREE.Color('#fbbf24')
    case 'error': return new THREE.Color('#fb7185')
    default: return new THREE.Color('#6366f1')
  }
}

// Deterministic scattered subset (~half) so render state does not depend on randomness.
function shouldActivateNode(index: number): boolean {
  return (index * 7) % 13 < 7
}

function NeuralNode({
  position,
  baseColor,
  activeColor,
  isActive,
  size = 0.08,
}: {
  position: [number, number, number]
  baseColor: THREE.Color
  activeColor: THREE.Color
  isActive: boolean
  size?: number
}) {
  const meshRef = useRef<THREE.Mesh>(null!)
  const glowRef = useRef<THREE.Mesh>(null!)

  useFrame(({ clock }) => {
    const t = clock.getElapsedTime()
    const s = isActive ? 1 + Math.sin(t * 3) * 0.3 : 1 + Math.sin(t * 0.5) * 0.1
    meshRef.current.scale.setScalar(s)

    const color = isActive ? activeColor : baseColor
    ;(meshRef.current.material as THREE.MeshStandardMaterial).color.lerp(color, 0.05)
    ;(meshRef.current.material as THREE.MeshStandardMaterial).emissive.lerp(color, 0.05)
    ;(meshRef.current.material as THREE.MeshStandardMaterial).emissiveIntensity = isActive ? 0.8 : 0.2

    if (glowRef.current) {
      ;(glowRef.current.material as THREE.MeshBasicMaterial).opacity = isActive ? 0.15 : 0.05
    }
  })

  return (
    <group position={position}>
      <Sphere ref={meshRef} args={[size, 16, 16]}>
        <meshStandardMaterial
          color={baseColor}
          emissive={baseColor}
          emissiveIntensity={0.2}
          roughness={0.3}
          metalness={0.8}
        />
      </Sphere>
      <Sphere ref={glowRef} args={[size * 3, 16, 16]}>
        <meshBasicMaterial
          color={baseColor}
          transparent
          opacity={0.05}
          depthWrite={false}
        />
      </Sphere>
    </group>
  )
}

function NeuralNetwork({ brainState }: { brainState: BrainState }) {
  const groupRef = useRef<THREE.Group>(null!)
  const activeColor = useMemo(() => getStateColor(brainState), [brainState])
  const isActive = brainState !== 'idle'

  // Generate neural network nodes in a sphere-like distribution
  const nodes = useMemo(() => {
    const positions: [number, number, number][] = []
    const count = 60

    // Core cluster
    for (let i = 0; i < 8; i++) {
      const phi = Math.acos(1 - 2 * (i + 0.5) / 8)
      const theta = Math.PI * (1 + Math.sqrt(5)) * i
      positions.push([
        Math.sin(phi) * Math.cos(theta) * 0.4,
        Math.sin(phi) * Math.sin(theta) * 0.4,
        Math.cos(phi) * 0.4,
      ])
    }

    // Middle layer
    for (let i = 0; i < 20; i++) {
      const phi = Math.acos(1 - 2 * (i + 0.5) / 20)
      const theta = Math.PI * (1 + Math.sqrt(5)) * i
      positions.push([
        Math.sin(phi) * Math.cos(theta) * 0.9,
        Math.sin(phi) * Math.sin(theta) * 0.9,
        Math.cos(phi) * 0.9,
      ])
    }

    // Outer layer
    for (let i = 0; i < count - 28; i++) {
      const phi = Math.acos(1 - 2 * (i + 0.5) / (count - 28))
      const theta = Math.PI * (1 + Math.sqrt(5)) * i
      positions.push([
        Math.sin(phi) * Math.cos(theta) * 1.5,
        Math.sin(phi) * Math.sin(theta) * 1.5,
        Math.cos(phi) * 1.5,
      ])
    }

    return positions
  }, [])

  // Generate connections between nearby nodes
  const connections = useMemo(() => {
    const lines: [THREE.Vector3, THREE.Vector3][] = []
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const dist = Math.sqrt(
          (nodes[i][0] - nodes[j][0]) ** 2 +
          (nodes[i][1] - nodes[j][1]) ** 2 +
          (nodes[i][2] - nodes[j][2]) ** 2
        )
        if (dist < 0.8) {
          lines.push([
            new THREE.Vector3(...nodes[i]),
            new THREE.Vector3(...nodes[j]),
          ])
        }
      }
    }
    return lines
  }, [nodes])

  useFrame(({ clock }) => {
    const speed = isActive ? 0.15 : 0.05
    groupRef.current.rotation.y = clock.getElapsedTime() * speed
    groupRef.current.rotation.x = Math.sin(clock.getElapsedTime() * 0.3) * 0.1
  })

  const baseColor = new THREE.Color('#6366f1')

  return (
    <group ref={groupRef}>
      {/* Central core */}
      <Float speed={2} floatIntensity={0.3}>
        <NeuralNode
          position={[0, 0, 0]}
          baseColor={new THREE.Color('#6366f1')}
          activeColor={activeColor}
          isActive={isActive}
          size={0.15}
        />
      </Float>

      {/* Network nodes */}
      {nodes.map((pos, i) => (
        <NeuralNode
          key={i}
          position={pos}
          baseColor={baseColor}
          activeColor={activeColor}
          isActive={isActive && shouldActivateNode(i)}
          size={i < 8 ? 0.06 : i < 28 ? 0.04 : 0.03}
        />
      ))}

      {/* Connections */}
      {connections.map((line, i) => (
        <Line
          key={i}
          points={line}
          color={isActive ? activeColor : baseColor}
          lineWidth={0.5}
          transparent
          opacity={isActive ? 0.2 : 0.06}
        />
      ))}
    </group>
  )
}

export function BrainScene({ brainState }: BrainSceneProps) {
  return (
    <Canvas
      camera={{ position: [0, 0, 3.5], fov: 50 }}
      style={{ background: 'transparent' }}
      gl={{ antialias: true, alpha: true }}
    >
      <ambientLight intensity={0.15} color="#6366f1" />
      <pointLight position={[3, 3, 3]} intensity={0.3} color="#22d3ee" />
      <pointLight position={[-3, -3, 2]} intensity={0.2} color="#a78bfa" />
      <pointLight position={[0, 3, -2]} intensity={0.15} color="#6366f1" />

      <NeuralNetwork brainState={brainState} />

      <EffectComposer>
        <Bloom
          intensity={0.8}
          luminanceThreshold={0.2}
          luminanceSmoothing={0.9}
          radius={0.8}
        />
        <Vignette darkness={0.5} offset={0.3} />
      </EffectComposer>

      <OrbitControls
        enablePan={false}
        enableZoom={true}
        minDistance={2}
        maxDistance={6}
        autoRotate={brainState === 'idle'}
        autoRotateSpeed={0.3}
      />
    </Canvas>
  )
}
