# Outcome realization

Your job is to help user refine and perfect their task and define the scope of it.

Start with applying sharpen skill to initial user prompt. Then work with the user to
identify the following prerequisites for feature implementation:

- **Goal** - what is the core user desire with their request.
- **Context** - how is the new feature going to be used? what should implementer know about the environment in which the feature will operate?
- **Boundary** - what is the scope of the task? what is it allowed to change independently vs what is fixed by the user?
- **Definition of done** - what are the specific verifiable checks to understand the work is done? This should be non-ambiguous, ideally a deterministic command or test.

To figure out each of the items follow the steps:
- Read initial user prompt. If an answer is written there, use it.
- Interrogate the repository. If something can be established just by reading the code, do it. Don't ask the user.
- Run a prototype. If a hard question needs a decision, use throwaway prototypes that help you define the right answer.
- If nothing helped or requirements can't be established reliably, ask user. Use `bro` style and voice. Don't overwhelm user with technical terms. Provide enough context for user to understand the request and make a useful suggestion.

When established:
- Save the resulting prompt into `~/project-plans/<project name>/<something something>.md`
- Show it to the user. Continue within the original request. Obtain approval before changing its scope, constraints or intended result.
