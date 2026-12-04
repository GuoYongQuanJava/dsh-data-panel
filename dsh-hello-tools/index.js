/**
 * A minimal DSH bundle: one model-facing tool, no dependencies, no build step.
 *
 * The definition is written as plain JSON Schema instead of importing
 * `defineTool`, so the package has no runtime imports and needs no peer
 * packages resolved when it is installed from Git.
 *
 * @module dsh-hello-tools
 */

export const name = 'hello-tools'
export const inject = ['tools']

const VERSION = '0.2.0'

/**
 * Build the greeting.
 * @param {{ name?: string }} args - model-supplied arguments.
 * @returns {string} the greeting text.
 */
function greet(args) {
  const who = typeof args.name === 'string' && args.name.trim() !== '' ? args.name.trim() : 'world'
  return `Hello, ${who}! — dsh-hello-tools ${VERSION}`
}

/**
 * Register the `say_hello` tool while the row is mounted.
 * @param {import('@deepseek-ai/cordis').Context} ctx - context carrying the tool registry.
 * @returns {void}
 */
export function apply(ctx) {
  ctx.tools.register({
    name: 'hello_tools_ping',
    description: 'Return a friendly greeting for a name. Use it to check that the hello-tools bundle is mounted.',
    parameters: {
      type: 'object',
      properties: {
        name: { type: 'string', description: 'Who to greet; defaults to "world".' },
      },
    },
    output: {
      schema: { type: 'string' },
      render: (_args, value) => [{ type: 'text', text: value }],
    },
    execute: args => Promise.resolve(greet(args)),
  })
}